"""Replay groups: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ReplayGroupStatus(StrEnum):
    """Where a replay group is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class ReplayGroup:
    """One replay group, with what the planners need to act on it."""

    code: str
    label: str
    title: str
    priority: int
    starts_at: int
    maximum: float
    visible: bool
    country: str
    feature_name: str
    amount: float
    contact_email: str
    status: ReplayGroupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ReplayGroupStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: ReplayGroupStatus) -> bool:
        match self.status:
            case ReplayGroupStatus.DRAFT:
                return next_ == ReplayGroupStatus.SUSPENDED
            case ReplayGroupStatus.PENDING:
                return next_ == ReplayGroupStatus.ACTIVE
            case ReplayGroupStatus.ACTIVE:
                match next_:
                    case ReplayGroupStatus.SUSPENDED | ReplayGroupStatus.CLOSED:
                        return True
                return False
            case ReplayGroupStatus.SUSPENDED:
                match next_:
                    case ReplayGroupStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: ReplayGroupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"replay group {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{'replay group'} {self.code}"

    def projected_volume(self) -> float:
        return round(self.amount * self.maximum, 2)

    def copy(self) -> ReplayGroup:
        return ReplayGroup(
            code=self.code,
            label=self.label,
            title=self.title,
            priority=self.priority,
            starts_at=self.starts_at,
            maximum=self.maximum,
            visible=self.visible,
            country=self.country,
            feature_name=self.feature_name,
            amount=self.amount,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_replay_group(code: str, label: str) -> ReplayGroup:
    """Starts a replay group in status draft."""
    return ReplayGroup(
        code=code,
        label=label,
        title="",
        priority=0,
        starts_at=0,
        maximum=0.0,
        visible=False,
        country="",
        feature_name="",
        amount=0.0,
        contact_email="",
        status=ReplayGroupStatus.DRAFT,
    )


class ReplayGroupRule(Protocol):
    """A rule a replay group must pass. Check returns its problems, or none."""

    def check(self, item: ReplayGroup) -> list[str]: ...


@dataclass
class ReplayGroupRequiredCodeRule:
    message: str

    def check(self, item: ReplayGroup) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ReplayGroupTitleLengthRule:
    max_length: int

    def check(self, item: ReplayGroup) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ReplayGroupCodePrefixRule:
    prefix: str

    def check(self, item: ReplayGroup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ReplayGroupValidator:
    """Runs every rule of a replay group."""

    rules: list[ReplayGroupRule]

    def validate(self, item: ReplayGroup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ReplayGroup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ReplayGroup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_replay_group_validator() -> ReplayGroupValidator:
    return ReplayGroupValidator(
        rules=[ReplayGroupRequiredCodeRule(message="replay group needs a value"), ReplayGroupTitleLengthRule(max_length=120), ReplayGroupCodePrefixRule(prefix="Q")],
    )


class ReplayGroupFactor(Protocol):
    """One step of the replay group calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ReplayGroup, value: float) -> float: ...


@dataclass
class PercentReplayGroupAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ReplayGroup, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CountryReplayGroupAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ReplayGroup, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ReplayGroupAmountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus amount times {self.weight}"

    def adjust(self, item: ReplayGroup, value: float) -> float:
        return value + item.amount * self.weight


@dataclass
class RoundingReplayGroupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ReplayGroup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ReplayGroupEngine:
    """Runs the replay group steps in order and keeps a trace of each."""

    steps: list[ReplayGroupFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ReplayGroup) -> float:
        current = item.projected_volume()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ReplayGroup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_replay_group_engine() -> ReplayGroupEngine:
    return ReplayGroupEngine(
        steps=[PercentReplayGroupAdjuster(percent=-4.8), CountryReplayGroupAdjuster(factors={"west": 0.8, "south": 1.26, "central": 0.73}), ReplayGroupAmountOffsetAdjuster(weight=0.69), RoundingReplayGroupAdjuster(step=5.0)],
        trace=[],
        floor=1.3,
        ceiling=36397.1,
    )


@dataclass
class ReplayGroupView:
    """How screens and exports show a replay group."""

    code: str
    label: str
    title: str
    priority: str
    starts_at: str
    maximum_text: str
    visible: str
    country_text: str
    feature_name: str
    amount: str
    contact_email_text: str
    status_label: str


def to_replay_group_view(item: ReplayGroup) -> ReplayGroupView:
    return ReplayGroupView(
        code=truncate(item.code, 80),
        label=item.label,
        title=item.title,
        priority=str(item.priority),
        starts_at=str(item.starts_at),
        maximum_text=format(item.maximum, ".2f"),
        visible=f"{item.visible}",
        country_text=item.country,
        feature_name=item.feature_name,
        amount=format(item.amount, ".2f"),
        contact_email_text=item.contact_email,
        status_label=f"{item.status}".upper(),
    )


def to_replay_group_views(items: list[ReplayGroup]) -> list[ReplayGroupView]:
    views: list[ReplayGroupView] = []
    for item in items:
        views.append(to_replay_group_view(item))
    return views


def sum_replay_group_view(view: ReplayGroupView) -> float:
    parsed_priority = int(view.priority)
    parsed_starts_at = int(view.starts_at)
    parsed_maximum = float(view.maximum_text)
    return float(parsed_priority) + float(parsed_starts_at) + parsed_maximum


@dataclass
class ReplayGroupReport:
    """Totals of replay groups by country."""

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


def build_replay_group_report(title: str, items: list[ReplayGroup], clock: Clock) -> ReplayGroupReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return ReplayGroupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_replay_group_code(code: str) -> str:
    """Puts a replay group code in its canonical RG- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RG-"):
        return clean
    return f"RG-{clean.replace(' ', '-')}"


def replay_group_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def replay_group_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def probe_replay_group() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("replay-group")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
