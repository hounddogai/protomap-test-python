"""Certification rules: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CertificationRuleStatus(StrEnum):
    """Where a certification rule is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class CertificationRule:
    """The record of a certification rule and its current status."""

    code: str
    title: str
    accuracy: float
    job_id: str
    category: str
    retries: int
    model_id: str
    status: CertificationRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CertificationRuleStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: CertificationRuleStatus) -> bool:
        match self.status:
            case CertificationRuleStatus.CREATED:
                return next_ == CertificationRuleStatus.PUBLISHED or next_ == CertificationRuleStatus.RETIRED
            case CertificationRuleStatus.VALIDATED:
                match next_:
                    case CertificationRuleStatus.PUBLISHED | CertificationRuleStatus.RETIRED:
                        return True
                return False
            case CertificationRuleStatus.PUBLISHED:
                return next_ == CertificationRuleStatus.RETIRED
        return False

    def move_to(self, next_: CertificationRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"certification rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_exposure(self) -> float:
        return round(self.accuracy * float(self.retries), 2)

    def copy(self) -> CertificationRule:
        return CertificationRule(
            code=self.code,
            title=self.title,
            accuracy=self.accuracy,
            job_id=self.job_id,
            category=self.category,
            retries=self.retries,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_certification_rule(code: str, title: str) -> CertificationRule:
    """Starts a certification rule in status created."""
    return CertificationRule(
        code=code,
        title=title,
        accuracy=0.0,
        job_id="",
        category="",
        retries=0,
        model_id="",
        status=CertificationRuleStatus.CREATED,
    )


class CertificationRuleRule(Protocol):
    """A rule a certification rule must pass. Check returns its problems, or none."""

    def check(self, item: CertificationRule) -> list[str]: ...


@dataclass
class CertificationRuleJobIdLengthRule:
    max_length: int

    def check(self, item: CertificationRule) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationRuleRequiredCategoryRule:
    message: str

    def check(self, item: CertificationRule) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class CertificationRuleCategoryLengthRule:
    max_length: int

    def check(self, item: CertificationRule) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CertificationRuleValidator:
    """Runs every rule of a certification rule."""

    rules: list[CertificationRuleRule]

    def validate(self, item: CertificationRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CertificationRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CertificationRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_certification_rule_validator() -> CertificationRuleValidator:
    return CertificationRuleValidator(
        rules=[CertificationRuleJobIdLengthRule(max_length=1000), CertificationRuleRequiredCategoryRule(message="certification rule needs this field"), CertificationRuleCategoryLengthRule(max_length=255)],
    )


@dataclass
class CertificationRuleView:
    """How screens and exports show a certification rule."""

    code: str
    title_text: str
    accuracy_text: str
    job_id: str
    category: str
    retries: str
    model_id: str
    status_label: str


def to_certification_rule_view(item: CertificationRule) -> CertificationRuleView:
    return CertificationRuleView(
        code=item.code,
        title_text=item.title,
        accuracy_text=format(item.accuracy, ".2f"),
        job_id=item.job_id,
        category=item.category,
        retries=str(item.retries),
        model_id=truncate(item.model_id, 40),
        status_label=f"{item.status}".upper(),
    )


def to_certification_rule_views(items: list[CertificationRule]) -> list[CertificationRuleView]:
    views: list[CertificationRuleView] = []
    for item in items:
        views.append(to_certification_rule_view(item))
    return views


def sum_certification_rule_view(view: CertificationRuleView) -> float:
    parsed_accuracy = float(view.accuracy_text)
    parsed_retries = int(view.retries)
    return parsed_accuracy + float(parsed_retries)


@dataclass
class CertificationRuleReport:
    """Totals of certification rules by category."""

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


def build_certification_rule_report(
    title: str,
    items: list[CertificationRule],
    clock: Clock,
) -> CertificationRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_exposure()
        counts[key] = counts.get(key, 0) + 1
    return CertificationRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_certification_rule() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("certification-rule")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def certification_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 0.92
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
