"""Idle cluster reviews: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IdleClusterReviewStatus(StrEnum):
    """Where a idle cluster review is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class IdleClusterReview:
    """A idle cluster review as the idle cluster team keeps it."""

    code: str
    title: str
    margin: float
    notes: str
    partition: str
    weight: float
    score: float
    pinned: bool
    floor_value: float
    archived: bool
    discount: float
    status: IdleClusterReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterReviewStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterReviewStatus) -> bool:
        match self.status:
            case IdleClusterReviewStatus.OPEN:
                match next_:
                    case IdleClusterReviewStatus.RESOLVED | IdleClusterReviewStatus.REOPENED:
                        return True
                return False
            case IdleClusterReviewStatus.IN_REVIEW:
                match next_:
                    case IdleClusterReviewStatus.REOPENED:
                        return True
                return False
            case IdleClusterReviewStatus.RESOLVED:
                match next_:
                    case IdleClusterReviewStatus.ARCHIVED:
                        return True
                return False
            case IdleClusterReviewStatus.REOPENED:
                match next_:
                    case IdleClusterReviewStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def effective_value(self) -> float:
        return round(self.discount * self.score, 2)

    def copy(self) -> IdleClusterReview:
        return IdleClusterReview(
            code=self.code,
            title=self.title,
            margin=self.margin,
            notes=self.notes,
            partition=self.partition,
            weight=self.weight,
            score=self.score,
            pinned=self.pinned,
            floor_value=self.floor_value,
            archived=self.archived,
            discount=self.discount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_idle_cluster_review(code: str, title: str) -> IdleClusterReview:
    """Starts a idle cluster review in status open."""
    return IdleClusterReview(
        code=code,
        title=title,
        margin=0.0,
        notes="",
        partition="",
        weight=0.0,
        score=0.0,
        pinned=False,
        floor_value=0.0,
        archived=False,
        discount=0.0,
        status=IdleClusterReviewStatus.OPEN,
    )


class IdleClusterReviewRule(Protocol):
    """A rule a idle cluster review must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterReview) -> list[str]: ...


@dataclass
class IdleClusterReviewPinnedGuardRule:
    limit: float

    def check(self, item: IdleClusterReview) -> list[str]:
        if item.pinned and item.margin > self.limit:
            return [f"margin {item.margin} exceeds {self.limit} while pinned"]
        return []


@dataclass
class IdleClusterReviewRequiredTitleRule:
    message: str

    def check(self, item: IdleClusterReview) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterReviewRequiredNotesRule:
    message: str

    def check(self, item: IdleClusterReview) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterReviewTitleLengthRule:
    max_length: int

    def check(self, item: IdleClusterReview) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterReviewAllowedPartitionRule:
    allowed: list[str]

    def check(self, item: IdleClusterReview) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.partition) in self.allowed:
            return [f"partition {item.partition} is expired"]
        return []


@dataclass
class IdleClusterReviewMarginRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterReview) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterReviewValidator:
    """Runs every rule of a idle cluster review."""

    rules: list[IdleClusterReviewRule]

    def validate(self, item: IdleClusterReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IdleClusterReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_review_validator() -> IdleClusterReviewValidator:
    return IdleClusterReviewValidator(
        rules=[IdleClusterReviewPinnedGuardRule(limit=3.6), IdleClusterReviewRequiredTitleRule(message="idle cluster review needs an entry"), IdleClusterReviewRequiredNotesRule(message="idle cluster review needs a value"), IdleClusterReviewTitleLengthRule(max_length=64), IdleClusterReviewAllowedPartitionRule(allowed=[]), IdleClusterReviewMarginRangeRule(min=9.7, max=3352.7)],
    )


class IdleClusterReviewStep(Protocol):
    """One step of the idle cluster review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterReview, value: float) -> float: ...


@dataclass
class RoundingIdleClusterReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapIdleClusterReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IdleClusterReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumIdleClusterReviewAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IdleClusterReview, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class IdleClusterReviewScoreOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus score times {self.weight}"

    def adjust(self, item: IdleClusterReview, value: float) -> float:
        return value + item.score * self.weight


@dataclass
class IdleClusterReviewEngine:
    """Runs the idle cluster review steps in order and keeps a trace of each."""

    steps: list[IdleClusterReviewStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: IdleClusterReview) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IdleClusterReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_idle_cluster_review_engine() -> IdleClusterReviewEngine:
    return IdleClusterReviewEngine(
        steps=[RoundingIdleClusterReviewAdjuster(step=0.05), CapIdleClusterReviewAdjuster(cap=9498.0), MinimumIdleClusterReviewAdjuster(minimum=6.8), IdleClusterReviewScoreOffsetAdjuster(weight=0.76)],
        trace=[],
        floor=2.7,
        ceiling=2567.8,
    )


@dataclass
class IdleClusterReviewView:
    """How screens and exports show a idle cluster review."""

    code: str
    title: str
    margin: str
    notes: str
    partition: str
    weight: str
    score: str
    pinned: str
    floor_value_text: str
    archived_text: str
    discount: str
    status_label: str


def to_idle_cluster_review_view(item: IdleClusterReview) -> IdleClusterReviewView:
    return IdleClusterReviewView(
        code=item.code,
        title=item.title,
        margin=format(item.margin, ".2f"),
        notes=item.notes,
        partition=truncate(item.partition, 80),
        weight=format(item.weight, ".2f"),
        score=format(item.score, ".2f"),
        pinned=f"{item.pinned}",
        floor_value_text=format(item.floor_value, ".2f"),
        archived_text=f"{item.archived}",
        discount=format(item.discount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_review_views(items: list[IdleClusterReview]) -> list[IdleClusterReviewView]:
    views: list[IdleClusterReviewView] = []
    for item in items:
        views.append(to_idle_cluster_review_view(item))
    return views


def sum_idle_cluster_review_view(view: IdleClusterReviewView) -> float:
    parsed_margin = float(view.margin)
    parsed_weight = float(view.weight)
    parsed_score = float(view.score)
    return parsed_margin + parsed_weight + parsed_score


@dataclass
class IdleClusterReviewReport:
    """Totals of idle cluster reviews by title."""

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


def build_idle_cluster_review_report(
    title: str,
    items: list[IdleClusterReview],
    clock: Clock,
) -> IdleClusterReviewReport:
    groups: dict[str, list[IdleClusterReview]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IdleClusterReview] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return IdleClusterReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_idle_cluster_review() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-review")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def idle_cluster_review_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def idle_cluster_review_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.14
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
