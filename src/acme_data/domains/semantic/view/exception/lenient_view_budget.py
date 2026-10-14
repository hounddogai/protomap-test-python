"""Lenient view budgets: the record, its validation rules, views, reports, and policies."""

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
from acme_data.kit.text import normalize


class LenientViewBudgetStatus(StrEnum):
    """Where a lenient view budget is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientViewBudget:
    """The record of a lenient view budget and its current status."""

    code: str
    name: str
    null_ratio: float
    checksum: str
    budget: float
    minimum: float
    starts_at: int
    pinned: bool
    active: bool
    cost: float
    external_ref: str
    status: LenientViewBudgetStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientViewBudgetStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientViewBudgetStatus) -> bool:
        match self.status:
            case LenientViewBudgetStatus.DRAFT:
                match next_:
                    case LenientViewBudgetStatus.SUSPENDED | LenientViewBudgetStatus.CLOSED:
                        return True
                return False
            case LenientViewBudgetStatus.PENDING:
                return next_ == LenientViewBudgetStatus.ACTIVE
            case LenientViewBudgetStatus.ACTIVE:
                return next_ == LenientViewBudgetStatus.SUSPENDED
            case LenientViewBudgetStatus.SUSPENDED:
                return next_ == LenientViewBudgetStatus.CLOSED
        return False

    def move_to(self, next_: LenientViewBudgetStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient view budget {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{'lenient view budget'} {self.code}"

    def net_load(self) -> float:
        return round(float(self.starts_at) * self.cost, 2)

    def copy(self) -> LenientViewBudget:
        return LenientViewBudget(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            checksum=self.checksum,
            budget=self.budget,
            minimum=self.minimum,
            starts_at=self.starts_at,
            pinned=self.pinned,
            active=self.active,
            cost=self.cost,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_lenient_view_budget(code: str, name: str) -> LenientViewBudget:
    """Starts a lenient view budget in status draft."""
    return LenientViewBudget(
        code=code,
        name=name,
        null_ratio=0.0,
        checksum="",
        budget=0.0,
        minimum=0.0,
        starts_at=0,
        pinned=False,
        active=False,
        cost=0.0,
        external_ref="",
        status=LenientViewBudgetStatus.DRAFT,
    )


class LenientViewBudgetRule(Protocol):
    """A rule a lenient view budget must pass. Check returns its problems, or none."""

    def check(self, item: LenientViewBudget) -> list[str]: ...


@dataclass
class LenientViewBudgetChecksumLengthRule:
    max_length: int

    def check(self, item: LenientViewBudget) -> list[str]:
        size = len(item.checksum)
        if size > self.max_length:
            return [f"checksum is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientViewBudgetStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientViewBudget) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class LenientViewBudgetPinnedGuardRule:
    limit: float

    def check(self, item: LenientViewBudget) -> list[str]:
        if item.pinned and item.null_ratio > self.limit:
            return [f"null ratio {item.null_ratio} exceeds {self.limit} while pinned"]
        return []


@dataclass
class LenientViewBudgetRequiredChecksumRule:
    message: str

    def check(self, item: LenientViewBudget) -> list[str]:
        if item.checksum.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientViewBudgetValidator:
    """Runs every rule of a lenient view budget."""

    rules: list[LenientViewBudgetRule]

    def validate(self, item: LenientViewBudget) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientViewBudget) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientViewBudget]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_view_budget_validator() -> LenientViewBudgetValidator:
    return LenientViewBudgetValidator(
        rules=[LenientViewBudgetChecksumLengthRule(max_length=120), LenientViewBudgetStartsAtRangeRule(min=120, max=1000), LenientViewBudgetPinnedGuardRule(limit=2.2), LenientViewBudgetRequiredChecksumRule(message="lenient view budget needs an entry")],
    )


@dataclass
class LenientViewBudgetView:
    """How screens and exports show a lenient view budget."""

    code: str
    name: str
    null_ratio: str
    checksum: str
    budget_text: str
    minimum: str
    starts_at_text: str
    pinned: str
    active: str
    cost: str
    external_ref: str
    status_label: str


def to_lenient_view_budget_view(item: LenientViewBudget) -> LenientViewBudgetView:
    return LenientViewBudgetView(
        code=item.code,
        name=item.name,
        null_ratio=format(item.null_ratio, ".2f"),
        checksum=item.checksum,
        budget_text=format(item.budget, ".2f"),
        minimum=format(item.minimum, ".2f"),
        starts_at_text=str(item.starts_at),
        pinned=f"{item.pinned}",
        active=f"{item.active}",
        cost=format(item.cost, ".2f"),
        external_ref=item.external_ref,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_view_budget_views(items: list[LenientViewBudget]) -> list[LenientViewBudgetView]:
    views: list[LenientViewBudgetView] = []
    for item in items:
        views.append(to_lenient_view_budget_view(item))
    return views


def sum_lenient_view_budget_view(view: LenientViewBudgetView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_budget = float(view.budget_text)
    parsed_minimum = float(view.minimum)
    return parsed_null_ratio + parsed_budget + parsed_minimum


@dataclass
class LenientViewBudgetReport:
    """Totals of lenient view budgets by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_lenient_view_budget_report(
    title: str,
    items: list[LenientViewBudget],
    clock: Clock,
) -> LenientViewBudgetReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_load()
        counts[key] = counts.get(key, 0) + 1
    return LenientViewBudgetReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_view_budget_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def probe_lenient_view_budget() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-view-budget")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def lenient_view_budget_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
