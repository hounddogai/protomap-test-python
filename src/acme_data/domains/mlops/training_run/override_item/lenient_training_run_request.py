"""Lenient training run requests: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientTrainingRunRequestStatus(StrEnum):
    """Where a lenient training run request is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LenientTrainingRunRequest:
    """A lenient training run request as the training run team keeps it."""

    code: str
    title: str
    external_ref: str
    owner_id: str
    weight: float
    starts_at: int
    status: LenientTrainingRunRequestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientTrainingRunRequestStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LenientTrainingRunRequestStatus) -> bool:
        match self.status:
            case LenientTrainingRunRequestStatus.DRAFT:
                match next_:
                    case LenientTrainingRunRequestStatus.CLOSED:
                        return True
                return False
            case LenientTrainingRunRequestStatus.PENDING:
                match next_:
                    case LenientTrainingRunRequestStatus.CLOSED:
                        return True
                return False
            case LenientTrainingRunRequestStatus.ACTIVE:
                return next_ == LenientTrainingRunRequestStatus.SUSPENDED
            case LenientTrainingRunRequestStatus.SUSPENDED:
                match next_:
                    case LenientTrainingRunRequestStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientTrainingRunRequestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient training run request {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_value(self) -> float:
        return round(self.weight + float(self.starts_at), 2)

    def copy(self) -> LenientTrainingRunRequest:
        return LenientTrainingRunRequest(
            code=self.code,
            title=self.title,
            external_ref=self.external_ref,
            owner_id=self.owner_id,
            weight=self.weight,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_lenient_training_run_request(code: str, title: str) -> LenientTrainingRunRequest:
    """Starts a lenient training run request in status draft."""
    return LenientTrainingRunRequest(
        code=code,
        title=title,
        external_ref="",
        owner_id="",
        weight=0.0,
        starts_at=0,
        status=LenientTrainingRunRequestStatus.DRAFT,
    )


class LenientTrainingRunRequestRule(Protocol):
    """A rule a lenient training run request must pass. Check returns its problems, or none."""

    def check(self, item: LenientTrainingRunRequest) -> list[str]: ...


@dataclass
class LenientTrainingRunRequestRequiredExternalRefRule:
    message: str

    def check(self, item: LenientTrainingRunRequest) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTrainingRunRequestStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: LenientTrainingRunRequest) -> list[str]:
        value = item.starts_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"starts at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"starts at {value} is above {self.max}")
        return problems


@dataclass
class LenientTrainingRunRequestTitleLengthRule:
    max_length: int

    def check(self, item: LenientTrainingRunRequest) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTrainingRunRequestCodeLengthRule:
    max_length: int

    def check(self, item: LenientTrainingRunRequest) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientTrainingRunRequestRequiredTitleRule:
    message: str

    def check(self, item: LenientTrainingRunRequest) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientTrainingRunRequestValidator:
    """Runs every rule of a lenient training run request."""

    rules: list[LenientTrainingRunRequestRule]

    def validate(self, item: LenientTrainingRunRequest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LenientTrainingRunRequest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientTrainingRunRequest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_training_run_request_validator() -> LenientTrainingRunRequestValidator:
    return LenientTrainingRunRequestValidator(
        rules=[LenientTrainingRunRequestRequiredExternalRefRule(message="lenient training run request needs a value"), LenientTrainingRunRequestStartsAtRangeRule(min=16, max=32), LenientTrainingRunRequestTitleLengthRule(max_length=3600), LenientTrainingRunRequestCodeLengthRule(max_length=1000), LenientTrainingRunRequestRequiredTitleRule(message="lenient training run request needs a value")],
    )


@dataclass
class LenientTrainingRunRequestView:
    """How screens and exports show a lenient training run request."""

    code: str
    title: str
    external_ref: str
    owner_id: str
    weight: str
    starts_at: str
    status_label: str


def to_lenient_training_run_request_view(item: LenientTrainingRunRequest) -> LenientTrainingRunRequestView:
    return LenientTrainingRunRequestView(
        code=item.code,
        title=item.title,
        external_ref=truncate(item.external_ref, 80),
        owner_id=item.owner_id,
        weight=format(item.weight, ".2f"),
        starts_at=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_lenient_training_run_request_views(
    items: list[LenientTrainingRunRequest],
) -> list[LenientTrainingRunRequestView]:
    views: list[LenientTrainingRunRequestView] = []
    for item in items:
        views.append(to_lenient_training_run_request_view(item))
    return views


def sum_lenient_training_run_request_view(view: LenientTrainingRunRequestView) -> float:
    parsed_weight = float(view.weight)
    parsed_starts_at = int(view.starts_at)
    return parsed_weight + float(parsed_starts_at)


@dataclass
class LenientTrainingRunRequestReport:
    """Totals of lenient training run requests by title."""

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


def build_lenient_training_run_request_report(
    title: str,
    items: list[LenientTrainingRunRequest],
    clock: Clock,
) -> LenientTrainingRunRequestReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_value()
        counts[key] = counts.get(key, 0) + 1
    return LenientTrainingRunRequestReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_training_run_request_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def lenient_training_run_request_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 60398.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 60398.0:
            break
        spent += amount
        accepted += 1
    return accepted
