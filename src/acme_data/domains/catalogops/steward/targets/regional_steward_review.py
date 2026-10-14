"""Regional steward reviews: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class RegionalStewardReviewStatus(StrEnum):
    """Where a regional steward review is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalStewardReview:
    """The record of a regional steward review and its current status."""

    code: str
    title: str
    tags: list[str]
    schema_version: int
    attempts: int
    row_count: int
    owner_id: str
    budget: float
    status: RegionalStewardReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalStewardReviewStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalStewardReviewStatus) -> bool:
        match self.status:
            case RegionalStewardReviewStatus.PROPOSED:
                return next_ == RegionalStewardReviewStatus.APPROVED or next_ == RegionalStewardReviewStatus.REJECTED
            case RegionalStewardReviewStatus.APPROVED:
                return next_ == RegionalStewardReviewStatus.REJECTED or next_ == RegionalStewardReviewStatus.WITHDRAWN
            case RegionalStewardReviewStatus.REJECTED:
                return next_ == RegionalStewardReviewStatus.WITHDRAWN
        return False

    def move_to(self, next_: RegionalStewardReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional steward review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{'regional steward review'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_value(self) -> float:
        return round(float(self.schema_version) + self.budget, 2)

    def copy(self) -> RegionalStewardReview:
        return RegionalStewardReview(
            code=self.code,
            title=self.title,
            tags=self.tags,
            schema_version=self.schema_version,
            attempts=self.attempts,
            row_count=self.row_count,
            owner_id=self.owner_id,
            budget=self.budget,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_regional_steward_review(code: str, title: str) -> RegionalStewardReview:
    """Starts a regional steward review in status proposed."""
    return RegionalStewardReview(
        code=code,
        title=title,
        tags=[],
        schema_version=0,
        attempts=0,
        row_count=0,
        owner_id="",
        budget=0.0,
        status=RegionalStewardReviewStatus.PROPOSED,
    )


class RegionalStewardReviewRule(Protocol):
    """A rule a regional steward review must pass. Check returns its problems, or none."""

    def check(self, item: RegionalStewardReview) -> list[str]: ...


@dataclass
class RegionalStewardReviewOwnerIdLengthRule:
    max_length: int

    def check(self, item: RegionalStewardReview) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalStewardReviewCodePrefixRule:
    prefix: str

    def check(self, item: RegionalStewardReview) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class RegionalStewardReviewBudgetRangeRule:
    min: float
    max: float

    def check(self, item: RegionalStewardReview) -> list[str]:
        value = item.budget
        if value < self.min or value > self.max:
            return [f"budget {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalStewardReviewRequiredCodeRule:
    message: str

    def check(self, item: RegionalStewardReview) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalStewardReviewRowCountRangeRule:
    min: int
    max: int

    def check(self, item: RegionalStewardReview) -> list[str]:
        value = item.row_count
        if value < self.min or value > self.max:
            return [f"row count {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RegionalStewardReviewValidator:
    """Runs every rule of a regional steward review."""

    rules: list[RegionalStewardReviewRule]

    def validate(self, item: RegionalStewardReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalStewardReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalStewardReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_steward_review_validator() -> RegionalStewardReviewValidator:
    return RegionalStewardReviewValidator(
        rules=[RegionalStewardReviewOwnerIdLengthRule(max_length=1000), RegionalStewardReviewCodePrefixRule(prefix="OPS"), RegionalStewardReviewBudgetRangeRule(min=1.8, max=855.8), RegionalStewardReviewRequiredCodeRule(message="regional steward review needs a value"), RegionalStewardReviewRowCountRangeRule(min=80, max=120)],
    )


class RegionalStewardReviewAdjuster(Protocol):
    """One step of the regional steward review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalStewardReview, value: float) -> float: ...


@dataclass
class MinimumRegionalStewardReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalStewardReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRegionalStewardReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RegionalStewardReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentRegionalStewardReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RegionalStewardReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalStewardReviewEngine:
    """Runs the regional steward review steps in order and keeps a trace of each."""

    steps: list[RegionalStewardReviewAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RegionalStewardReview) -> float:
        current = item.adjusted_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RegionalStewardReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_regional_steward_review_engine() -> RegionalStewardReviewEngine:
    return RegionalStewardReviewEngine(
        steps=[MinimumRegionalStewardReviewAdjuster(minimum=4.7), RoundingRegionalStewardReviewAdjuster(step=5.0), PercentRegionalStewardReviewAdjuster(percent=-2.9)],
        trace=[],
        floor=1.1,
        ceiling=7629.3,
    )


@dataclass
class RegionalStewardReviewView:
    """How screens and exports show a regional steward review."""

    code: str
    title_text: str
    schema_version: str
    attempts: str
    row_count: str
    owner_id: str
    budget: str
    status_label: str


def to_regional_steward_review_view(item: RegionalStewardReview) -> RegionalStewardReviewView:
    return RegionalStewardReviewView(
        code=truncate(item.code, 80),
        title_text=item.title,
        schema_version=str(item.schema_version),
        attempts=str(item.attempts),
        row_count=str(item.row_count),
        owner_id=item.owner_id,
        budget=format(item.budget, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_regional_steward_review_views(items: list[RegionalStewardReview]) -> list[RegionalStewardReviewView]:
    views: list[RegionalStewardReviewView] = []
    for item in items:
        views.append(to_regional_steward_review_view(item))
    return views


def sum_regional_steward_review_view(view: RegionalStewardReviewView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_attempts = int(view.attempts)
    parsed_row_count = int(view.row_count)
    return float(parsed_schema_version) + float(parsed_attempts) + float(parsed_row_count)


@dataclass
class RegionalStewardReviewReport:
    """Totals of regional steward reviews by title."""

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


def build_regional_steward_review_report(
    title: str,
    items: list[RegionalStewardReview],
    clock: Clock,
) -> RegionalStewardReviewReport:
    groups: dict[str, list[RegionalStewardReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[RegionalStewardReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return RegionalStewardReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_regional_steward_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-steward-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def regional_steward_review_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def regional_steward_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3148.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3148.0:
            break
        spent += amount
        accepted += 1
    return accepted
