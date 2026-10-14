"""Join path tiers: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class JoinPathTierStatus(StrEnum):
    """Where a join path tier is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class JoinPathTier:
    """One join path tier, with what the planners need to act on it."""

    code: str
    label: str
    budget: float
    accuracy: float
    owner_id: str
    approved: bool
    unit: str
    country: str
    visible: bool
    currency: str
    status: JoinPathTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case JoinPathTierStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: JoinPathTierStatus) -> bool:
        match self.status:
            case JoinPathTierStatus.NEW:
                match next_:
                    case JoinPathTierStatus.DONE:
                        return True
                return False
            case JoinPathTierStatus.QUEUED:
                return next_ == JoinPathTierStatus.RUNNING or next_ == JoinPathTierStatus.FAILED
            case JoinPathTierStatus.RUNNING:
                match next_:
                    case JoinPathTierStatus.DONE | JoinPathTierStatus.FAILED:
                        return True
                return False
            case JoinPathTierStatus.DONE:
                return next_ == JoinPathTierStatus.FAILED
        return False

    def move_to(self, next_: JoinPathTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"join path tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def projected_volume(self) -> float:
        return round(self.budget * self.accuracy, 2)

    def copy(self) -> JoinPathTier:
        return JoinPathTier(
            code=self.code,
            label=self.label,
            budget=self.budget,
            accuracy=self.accuracy,
            owner_id=self.owner_id,
            approved=self.approved,
            unit=self.unit,
            country=self.country,
            visible=self.visible,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_join_path_tier(code: str, label: str) -> JoinPathTier:
    """Starts a join path tier in status new."""
    return JoinPathTier(
        code=code,
        label=label,
        budget=0.0,
        accuracy=0.0,
        owner_id="",
        approved=False,
        unit="",
        country="",
        visible=False,
        currency="",
        status=JoinPathTierStatus.NEW,
    )


class JoinPathTierRule(Protocol):
    """A rule a join path tier must pass. Check returns its problems, or none."""

    def check(self, item: JoinPathTier) -> list[str]: ...


@dataclass
class JoinPathTierRequiredUnitRule:
    message: str

    def check(self, item: JoinPathTier) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathTierApprovedGuardRule:
    limit: float

    def check(self, item: JoinPathTier) -> list[str]:
        if item.approved and item.budget > self.limit:
            return [f"budget {item.budget} exceeds {self.limit} while approved"]
        return []


@dataclass
class JoinPathTierRequiredLabelRule:
    message: str

    def check(self, item: JoinPathTier) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class JoinPathTierValidator:
    """Runs every rule of a join path tier."""

    rules: list[JoinPathTierRule]

    def validate(self, item: JoinPathTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: JoinPathTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[JoinPathTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_join_path_tier_validator() -> JoinPathTierValidator:
    return JoinPathTierValidator(
        rules=[JoinPathTierRequiredUnitRule(message="join path tier needs an entry"), JoinPathTierApprovedGuardRule(limit=1.8), JoinPathTierRequiredLabelRule(message="join path tier needs a value")],
    )


@dataclass
class JoinPathTierReport:
    """Totals of join path tiers by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_join_path_tier_report(title: str, items: list[JoinPathTier], clock: Clock) -> JoinPathTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return JoinPathTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_join_path_tier(score: float) -> str:
    """Names the band a join path tier score falls in."""
    if score < 14.5:
        return "elevated"
    if score < 59.0:
        return "watch"
    if score < 81.2:
        return "minimal"
    return "low"


def join_path_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 61013.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 61013.0:
            break
        spent += amount
        accepted += 1
    return accepted


def join_path_tier_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
