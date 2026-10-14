"""Global cursor milestones: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalCursorMilestoneStatus(StrEnum):
    """Where a global cursor milestone is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class GlobalCursorMilestone:
    """One global cursor milestone, with what the planners need to act on it."""

    code: str
    title: str
    visible: bool
    null_ratio: float
    capacity: int
    weight: float
    ceiling: float
    locale: str
    timezone: str
    contact_email: str
    channel: str
    status: GlobalCursorMilestoneStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalCursorMilestoneStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: GlobalCursorMilestoneStatus) -> bool:
        match self.status:
            case GlobalCursorMilestoneStatus.CREATED:
                return next_ == GlobalCursorMilestoneStatus.VALIDATED or next_ == GlobalCursorMilestoneStatus.PUBLISHED
            case GlobalCursorMilestoneStatus.VALIDATED:
                match next_:
                    case GlobalCursorMilestoneStatus.PUBLISHED:
                        return True
                return False
            case GlobalCursorMilestoneStatus.PUBLISHED:
                return next_ == GlobalCursorMilestoneStatus.RETIRED
        return False

    def move_to(self, next_: GlobalCursorMilestoneStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global cursor milestone {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def projected_total(self) -> float:
        return round(self.weight + self.null_ratio, 2)

    def copy(self) -> GlobalCursorMilestone:
        return GlobalCursorMilestone(
            code=self.code,
            title=self.title,
            visible=self.visible,
            null_ratio=self.null_ratio,
            capacity=self.capacity,
            weight=self.weight,
            ceiling=self.ceiling,
            locale=self.locale,
            timezone=self.timezone,
            contact_email=self.contact_email,
            channel=self.channel,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_global_cursor_milestone(code: str, title: str) -> GlobalCursorMilestone:
    """Starts a global cursor milestone in status created."""
    return GlobalCursorMilestone(
        code=code,
        title=title,
        visible=False,
        null_ratio=0.0,
        capacity=0,
        weight=0.0,
        ceiling=0.0,
        locale="",
        timezone="",
        contact_email="",
        channel="",
        status=GlobalCursorMilestoneStatus.CREATED,
    )


class GlobalCursorMilestoneRule(Protocol):
    """A rule a global cursor milestone must pass. Check returns its problems, or none."""

    def check(self, item: GlobalCursorMilestone) -> list[str]: ...


@dataclass
class GlobalCursorMilestoneCeilingRangeRule:
    min: float
    max: float

    def check(self, item: GlobalCursorMilestone) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalCursorMilestoneRequiredTitleRule:
    message: str

    def check(self, item: GlobalCursorMilestone) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalCursorMilestoneNullRatioRangeRule:
    min: float
    max: float

    def check(self, item: GlobalCursorMilestone) -> list[str]:
        value = item.null_ratio
        if value < self.min or value > self.max:
            return [f"null ratio {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalCursorMilestoneValidator:
    """Runs every rule of a global cursor milestone."""

    rules: list[GlobalCursorMilestoneRule]

    def validate(self, item: GlobalCursorMilestone) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalCursorMilestone) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalCursorMilestone]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_cursor_milestone_validator() -> GlobalCursorMilestoneValidator:
    return GlobalCursorMilestoneValidator(
        rules=[GlobalCursorMilestoneCeilingRangeRule(min=9.8, max=311.9), GlobalCursorMilestoneRequiredTitleRule(message="global cursor milestone needs this field"), GlobalCursorMilestoneNullRatioRangeRule(min=2.5, max=1146.8)],
    )


@dataclass
class GlobalCursorMilestoneReport:
    """Totals of global cursor milestones by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_global_cursor_milestone_report(
    title: str,
    items: list[GlobalCursorMilestone],
    clock: Clock,
) -> GlobalCursorMilestoneReport:
    groups: dict[str, list[GlobalCursorMilestone]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalCursorMilestone] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return GlobalCursorMilestoneReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_cursor_milestone_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 2039.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 2039.0:
            break
        spent += amount
        accepted += 1
    return accepted


def global_cursor_milestone_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 0.45
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_global_cursor_milestone() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-cursor-milestone")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls
