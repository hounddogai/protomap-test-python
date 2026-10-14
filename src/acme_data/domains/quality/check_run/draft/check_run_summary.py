"""Check run summaries: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CheckRunSummaryStatus(StrEnum):
    """Where a check run summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CheckRunSummary:
    """One check run summary, with what the planners need to act on it."""

    code: str
    title: str
    schema_version: int
    source: str
    attempts: int
    weight: float
    unit: str
    status: CheckRunSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CheckRunSummaryStatus) -> bool:
        match self.status:
            case CheckRunSummaryStatus.DRAFT:
                match next_:
                    case CheckRunSummaryStatus.PENDING | CheckRunSummaryStatus.ACTIVE:
                        return True
                return False
            case CheckRunSummaryStatus.PENDING:
                return next_ == CheckRunSummaryStatus.ACTIVE
            case CheckRunSummaryStatus.ACTIVE:
                match next_:
                    case CheckRunSummaryStatus.SUSPENDED | CheckRunSummaryStatus.CLOSED:
                        return True
                return False
            case CheckRunSummaryStatus.SUSPENDED:
                return next_ == CheckRunSummaryStatus.CLOSED
        return False

    def move_to(self, next_: CheckRunSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.schema_version += 1

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_exposure(self) -> float:
        return round(float(self.schema_version) - float(self.attempts), 2)

    def copy(self) -> CheckRunSummary:
        return CheckRunSummary(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            source=self.source,
            attempts=self.attempts,
            weight=self.weight,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_check_run_summary(code: str, title: str) -> CheckRunSummary:
    """Starts a check run summary in status draft."""
    return CheckRunSummary(
        code=code,
        title=title,
        schema_version=0,
        source="",
        attempts=0,
        weight=0.0,
        unit="",
        status=CheckRunSummaryStatus.DRAFT,
    )


class CheckRunSummaryRule(Protocol):
    """A rule a check run summary must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunSummary) -> list[str]: ...


@dataclass
class CheckRunSummarySourceLengthRule:
    max_length: int

    def check(self, item: CheckRunSummary) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunSummaryCodePrefixRule:
    prefix: str

    def check(self, item: CheckRunSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CheckRunSummaryCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunSummary) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunSummaryRequiredSourceRule:
    message: str

    def check(self, item: CheckRunSummary) -> list[str]:
        if item.source.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunSummaryValidator:
    """Runs every rule of a check run summary."""

    rules: list[CheckRunSummaryRule]

    def validate(self, item: CheckRunSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CheckRunSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_summary_validator() -> CheckRunSummaryValidator:
    return CheckRunSummaryValidator(
        rules=[CheckRunSummarySourceLengthRule(max_length=120), CheckRunSummaryCodePrefixRule(prefix="X"), CheckRunSummaryCodeLengthRule(max_length=255), CheckRunSummaryRequiredSourceRule(message="check run summary needs a value")],
    )


@dataclass
class CheckRunSummaryReport:
    """Totals of check run summaries by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_check_run_summary_report(title: str, items: list[CheckRunSummary], clock: Clock) -> CheckRunSummaryReport:
    groups: dict[str, list[CheckRunSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CheckRunSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_exposure()), 2)
        counts[key] = len(members)
    return CheckRunSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def check_run_summary_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 16510.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 16510.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_check_run_summary_code(code: str) -> str:
    """Puts a check run summary code in its canonical CRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRS-"):
        return clean
    return f"CRS-{clean.replace(' ', '-')}"


def probe_check_run_summary() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-summary")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def check_run_summary_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 3600
