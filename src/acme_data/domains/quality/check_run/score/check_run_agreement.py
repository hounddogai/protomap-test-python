"""Check run agreements: the record, its validation rules, views, reports, and policies."""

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


class CheckRunAgreementStatus(StrEnum):
    """Where a check run agreement is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CheckRunAgreement:
    """The record of a check run agreement and its current status."""

    code: str
    title: str
    category: str
    approved: bool
    minimum: float
    visible: bool
    owner_team: str
    pinned: bool
    revision: int
    status: CheckRunAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunAgreementStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CheckRunAgreementStatus) -> bool:
        match self.status:
            case CheckRunAgreementStatus.IDLE:
                match next_:
                    case CheckRunAgreementStatus.READY | CheckRunAgreementStatus.STOPPED:
                        return True
                return False
            case CheckRunAgreementStatus.WARMING:
                return next_ == CheckRunAgreementStatus.DRAINING or next_ == CheckRunAgreementStatus.STOPPED
            case CheckRunAgreementStatus.READY:
                match next_:
                    case CheckRunAgreementStatus.DRAINING | CheckRunAgreementStatus.STOPPED:
                        return True
                return False
            case CheckRunAgreementStatus.DRAINING:
                match next_:
                    case CheckRunAgreementStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def weighted_exposure(self) -> float:
        return round(float(self.revision) * self.minimum, 2)

    def copy(self) -> CheckRunAgreement:
        return CheckRunAgreement(
            code=self.code,
            title=self.title,
            category=self.category,
            approved=self.approved,
            minimum=self.minimum,
            visible=self.visible,
            owner_team=self.owner_team,
            pinned=self.pinned,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_check_run_agreement(code: str, title: str) -> CheckRunAgreement:
    """Starts a check run agreement in status idle."""
    return CheckRunAgreement(
        code=code,
        title=title,
        category="",
        approved=False,
        minimum=0.0,
        visible=False,
        owner_team="",
        pinned=False,
        revision=0,
        status=CheckRunAgreementStatus.IDLE,
    )


class CheckRunAgreementRule(Protocol):
    """A rule a check run agreement must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunAgreement) -> list[str]: ...


@dataclass
class CheckRunAgreementMinimumRangeRule:
    min: float
    max: float

    def check(self, item: CheckRunAgreement) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class CheckRunAgreementAllowedCodeRule:
    allowed: list[str]

    def check(self, item: CheckRunAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is expired"]
        return []


@dataclass
class CheckRunAgreementRevisionRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunAgreement) -> list[str]:
        value = item.revision
        if value < self.min or value > self.max:
            return [f"revision {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class CheckRunAgreementValidator:
    """Runs every rule of a check run agreement."""

    rules: list[CheckRunAgreementRule]

    def validate(self, item: CheckRunAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_agreement_validator() -> CheckRunAgreementValidator:
    return CheckRunAgreementValidator(
        rules=[CheckRunAgreementMinimumRangeRule(min=4.7, max=4386.5), CheckRunAgreementAllowedCodeRule(allowed=["rolling", "tiered"]), CheckRunAgreementRevisionRangeRule(min=64, max=3600)],
    )


@dataclass
class CheckRunAgreementView:
    """How screens and exports show a check run agreement."""

    code: str
    title_text: str
    category_text: str
    approved: str
    minimum_text: str
    visible: str
    owner_team: str
    pinned: str
    revision: str
    status_label: str


def to_check_run_agreement_view(item: CheckRunAgreement) -> CheckRunAgreementView:
    return CheckRunAgreementView(
        code=item.code,
        title_text=item.title,
        category_text=item.category,
        approved=f"{item.approved}",
        minimum_text=format(item.minimum, ".2f"),
        visible=f"{item.visible}",
        owner_team=item.owner_team,
        pinned=f"{item.pinned}",
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_check_run_agreement_views(items: list[CheckRunAgreement]) -> list[CheckRunAgreementView]:
    views: list[CheckRunAgreementView] = []
    for item in items:
        views.append(to_check_run_agreement_view(item))
    return views


def sum_check_run_agreement_view(view: CheckRunAgreementView) -> float:
    parsed_minimum = float(view.minimum_text)
    parsed_revision = int(view.revision)
    return parsed_minimum + float(parsed_revision)


@dataclass
class CheckRunAgreementReport:
    """Totals of check run agreements by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_check_run_agreement_report(
    title: str,
    items: list[CheckRunAgreement],
    clock: Clock,
) -> CheckRunAgreementReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return CheckRunAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_check_run_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def check_run_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def check_run_agreement_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"
