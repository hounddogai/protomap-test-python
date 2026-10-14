"""Guardrail summaries: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GuardrailSummaryStatus(StrEnum):
    """Where a guardrail summary is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GuardrailSummary:
    """A guardrail summary as the guardrail team keeps it."""

    code: str
    name: str
    retries: int
    budget: float
    maximum: float
    job_id: str
    watermark: int
    score: float
    status: GuardrailSummaryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GuardrailSummaryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GuardrailSummaryStatus) -> bool:
        match self.status:
            case GuardrailSummaryStatus.DRAFT:
                match next_:
                    case GuardrailSummaryStatus.ACTIVE | GuardrailSummaryStatus.CLOSED:
                        return True
                return False
            case GuardrailSummaryStatus.PENDING:
                return next_ == GuardrailSummaryStatus.SUSPENDED
            case GuardrailSummaryStatus.ACTIVE:
                match next_:
                    case GuardrailSummaryStatus.SUSPENDED:
                        return True
                return False
            case GuardrailSummaryStatus.SUSPENDED:
                match next_:
                    case GuardrailSummaryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GuardrailSummaryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"guardrail summary {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def projected_exposure(self) -> float:
        return round(float(self.retries) * float(self.watermark), 2)

    def copy(self) -> GuardrailSummary:
        return GuardrailSummary(
            code=self.code,
            name=self.name,
            retries=self.retries,
            budget=self.budget,
            maximum=self.maximum,
            job_id=self.job_id,
            watermark=self.watermark,
            score=self.score,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_guardrail_summary(code: str, name: str) -> GuardrailSummary:
    """Starts a guardrail summary in status draft."""
    return GuardrailSummary(
        code=code,
        name=name,
        retries=0,
        budget=0.0,
        maximum=0.0,
        job_id="",
        watermark=0,
        score=0.0,
        status=GuardrailSummaryStatus.DRAFT,
    )


class GuardrailSummaryRule(Protocol):
    """A rule a guardrail summary must pass. Check returns its problems, or none."""

    def check(self, item: GuardrailSummary) -> list[str]: ...


@dataclass
class GuardrailSummaryRetriesRangeRule:
    min: int
    max: int

    def check(self, item: GuardrailSummary) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class GuardrailSummaryBudgetRangeRule:
    min: float
    max: float

    def check(self, item: GuardrailSummary) -> list[str]:
        value = item.budget
        problems: list[str] = []
        if value < self.min:
            problems.append(f"budget {value} is below {self.min}")
        if value > self.max:
            problems.append(f"budget {value} is above {self.max}")
        return problems


@dataclass
class GuardrailSummaryNameLengthRule:
    max_length: int

    def check(self, item: GuardrailSummary) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GuardrailSummaryCodePrefixRule:
    prefix: str

    def check(self, item: GuardrailSummary) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GuardrailSummaryValidator:
    """Runs every rule of a guardrail summary."""

    rules: list[GuardrailSummaryRule]

    def validate(self, item: GuardrailSummary) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GuardrailSummary) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GuardrailSummary]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_guardrail_summary_validator() -> GuardrailSummaryValidator:
    return GuardrailSummaryValidator(
        rules=[GuardrailSummaryRetriesRangeRule(min=1000, max=1000), GuardrailSummaryBudgetRangeRule(min=2.3, max=2584.8), GuardrailSummaryNameLengthRule(max_length=16), GuardrailSummaryCodePrefixRule(prefix="X")],
    )


@dataclass
class GuardrailSummaryView:
    """How screens and exports show a guardrail summary."""

    code: str
    name: str
    retries_text: str
    budget: str
    maximum: str
    job_id_text: str
    watermark: str
    score: str
    status_label: str


def to_guardrail_summary_view(item: GuardrailSummary) -> GuardrailSummaryView:
    return GuardrailSummaryView(
        code=item.code,
        name=item.name,
        retries_text=str(item.retries),
        budget=format(item.budget, ".2f"),
        maximum=format(item.maximum, ".2f"),
        job_id_text=item.job_id,
        watermark=str(item.watermark),
        score=format(item.score, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_guardrail_summary_views(items: list[GuardrailSummary]) -> list[GuardrailSummaryView]:
    views: list[GuardrailSummaryView] = []
    for item in items:
        views.append(to_guardrail_summary_view(item))
    return views


def sum_guardrail_summary_view(view: GuardrailSummaryView) -> float:
    parsed_retries = int(view.retries_text)
    parsed_budget = float(view.budget)
    parsed_maximum = float(view.maximum)
    return float(parsed_retries) + parsed_budget + parsed_maximum


@dataclass
class GuardrailSummaryReport:
    """Totals of guardrail summaries by name."""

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


def build_guardrail_summary_report(
    title: str,
    items: list[GuardrailSummary],
    clock: Clock,
) -> GuardrailSummaryReport:
    groups: dict[str, list[GuardrailSummary]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GuardrailSummary] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_exposure()), 2)
        counts[key] = len(members)
    return GuardrailSummaryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_guardrail_summary_code(code: str) -> str:
    """Puts a guardrail summary code in its canonical GS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GS-"):
        return clean
    return f"GS-{clean.replace(' ', '-')}"


def classify_guardrail_summary(score: float) -> str:
    """Names the band a guardrail summary score falls in."""
    if score < 44.5:
        return "elevated"
    if score < 94.8:
        return "medium"
    return "high"
