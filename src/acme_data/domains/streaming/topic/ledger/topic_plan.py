"""Topic plans: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TopicPlanStatus(StrEnum):
    """Where a topic plan is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class TopicPlan:
    """One topic plan, with what the planners need to act on it."""

    code: str
    label: str
    priority: int
    limit: int
    bytes_scanned: int
    archived: bool
    contact_email: str
    status: TopicPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TopicPlanStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: TopicPlanStatus) -> bool:
        match self.status:
            case TopicPlanStatus.PLANNED:
                return next_ == TopicPlanStatus.SCHEDULED or next_ == TopicPlanStatus.COMPLETED
            case TopicPlanStatus.SCHEDULED:
                return next_ == TopicPlanStatus.CANCELLED
            case TopicPlanStatus.IN_PROGRESS:
                return next_ == TopicPlanStatus.COMPLETED or next_ == TopicPlanStatus.CANCELLED
            case TopicPlanStatus.COMPLETED:
                return next_ == TopicPlanStatus.CANCELLED
        return False

    def move_to(self, next_: TopicPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"topic plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'topic plan'} {self.code}"

    def effective_total(self) -> float:
        return round(float(self.limit) - float(self.bytes_scanned), 2)

    def copy(self) -> TopicPlan:
        return TopicPlan(
            code=self.code,
            label=self.label,
            priority=self.priority,
            limit=self.limit,
            bytes_scanned=self.bytes_scanned,
            archived=self.archived,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_topic_plan(code: str, label: str) -> TopicPlan:
    """Starts a topic plan in status planned."""
    return TopicPlan(
        code=code,
        label=label,
        priority=0,
        limit=0,
        bytes_scanned=0,
        archived=False,
        contact_email="",
        status=TopicPlanStatus.PLANNED,
    )


class TopicPlanRule(Protocol):
    """A rule a topic plan must pass. Check returns its problems, or none."""

    def check(self, item: TopicPlan) -> list[str]: ...


@dataclass
class TopicPlanLabelLengthRule:
    max_length: int

    def check(self, item: TopicPlan) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicPlanRequiredLabelRule:
    message: str

    def check(self, item: TopicPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class TopicPlanLimitRangeRule:
    min: int
    max: int

    def check(self, item: TopicPlan) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class TopicPlanAllowedCodeRule:
    allowed: list[str]

    def check(self, item: TopicPlan) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is inconsistent"]
        return []


@dataclass
class TopicPlanCodeLengthRule:
    max_length: int

    def check(self, item: TopicPlan) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicPlanContactEmailLengthRule:
    max_length: int

    def check(self, item: TopicPlan) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TopicPlanValidator:
    """Runs every rule of a topic plan."""

    rules: list[TopicPlanRule]

    def validate(self, item: TopicPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: TopicPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TopicPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_topic_plan_validator() -> TopicPlanValidator:
    return TopicPlanValidator(
        rules=[TopicPlanLabelLengthRule(max_length=120), TopicPlanRequiredLabelRule(message="topic plan needs a value"), TopicPlanLimitRangeRule(min=80, max=1000), TopicPlanAllowedCodeRule(allowed=[]), TopicPlanCodeLengthRule(max_length=80), TopicPlanContactEmailLengthRule(max_length=120)],
    )


@dataclass
class TopicPlanView:
    """How screens and exports show a topic plan."""

    code: str
    label: str
    priority: str
    limit: str
    bytes_scanned_text: str
    archived: str
    contact_email: str
    status_label: str


def to_topic_plan_view(item: TopicPlan) -> TopicPlanView:
    return TopicPlanView(
        code=item.code,
        label=item.label,
        priority=str(item.priority),
        limit=str(item.limit),
        bytes_scanned_text=str(item.bytes_scanned),
        archived=f"{item.archived}",
        contact_email=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_topic_plan_views(items: list[TopicPlan]) -> list[TopicPlanView]:
    views: list[TopicPlanView] = []
    for item in items:
        views.append(to_topic_plan_view(item))
    return views


def sum_topic_plan_view(view: TopicPlanView) -> float:
    parsed_priority = int(view.priority)
    parsed_limit = int(view.limit)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return float(parsed_priority) + float(parsed_limit) + float(parsed_bytes_scanned)


@dataclass
class TopicPlanReport:
    """Totals of topic plans by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_topic_plan_report(title: str, items: list[TopicPlan], clock: Clock) -> TopicPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return TopicPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_topic_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("topic-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def topic_plan_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def normalize_topic_plan_code(code: str) -> str:
    """Puts a topic plan code in its canonical TP- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("TP-"):
        return clean
    return f"TP-{clean.replace(' ', '-')}"


def topic_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
