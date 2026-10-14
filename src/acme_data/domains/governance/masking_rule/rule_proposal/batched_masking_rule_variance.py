"""Batched masking rule variances: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class BatchedMaskingRuleVarianceStatus(StrEnum):
    """Where a batched masking rule variance is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedMaskingRuleVariance:
    """The record of a batched masking rule variance and its current status."""

    code: str
    name: str
    score: float
    null_ratio: float
    expires_at: int
    notes: str
    status: BatchedMaskingRuleVarianceStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedMaskingRuleVarianceStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedMaskingRuleVarianceStatus) -> bool:
        match self.status:
            case BatchedMaskingRuleVarianceStatus.PROPOSED:
                match next_:
                    case BatchedMaskingRuleVarianceStatus.REJECTED:
                        return True
                return False
            case BatchedMaskingRuleVarianceStatus.APPROVED:
                match next_:
                    case BatchedMaskingRuleVarianceStatus.REJECTED | BatchedMaskingRuleVarianceStatus.WITHDRAWN:
                        return True
                return False
            case BatchedMaskingRuleVarianceStatus.REJECTED:
                return next_ == BatchedMaskingRuleVarianceStatus.WITHDRAWN
        return False

    def move_to(self, next_: BatchedMaskingRuleVarianceStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched masking rule variance {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_exposure(self) -> float:
        return round(self.null_ratio * float(self.expires_at), 2)

    def copy(self) -> BatchedMaskingRuleVariance:
        return BatchedMaskingRuleVariance(
            code=self.code,
            name=self.name,
            score=self.score,
            null_ratio=self.null_ratio,
            expires_at=self.expires_at,
            notes=self.notes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_batched_masking_rule_variance(code: str, name: str) -> BatchedMaskingRuleVariance:
    """Starts a batched masking rule variance in status proposed."""
    return BatchedMaskingRuleVariance(
        code=code,
        name=name,
        score=0.0,
        null_ratio=0.0,
        expires_at=0,
        notes="",
        status=BatchedMaskingRuleVarianceStatus.PROPOSED,
    )


class BatchedMaskingRuleVarianceRule(Protocol):
    """A rule a batched masking rule variance must pass. Check returns its problems, or none."""

    def check(self, item: BatchedMaskingRuleVariance) -> list[str]: ...


@dataclass
class BatchedMaskingRuleVarianceRequiredNameRule:
    message: str

    def check(self, item: BatchedMaskingRuleVariance) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMaskingRuleVarianceNameLengthRule:
    max_length: int

    def check(self, item: BatchedMaskingRuleVariance) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedMaskingRuleVarianceRequiredNotesRule:
    message: str

    def check(self, item: BatchedMaskingRuleVariance) -> list[str]:
        if item.notes.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedMaskingRuleVarianceValidator:
    """Runs every rule of a batched masking rule variance."""

    rules: list[BatchedMaskingRuleVarianceRule]

    def validate(self, item: BatchedMaskingRuleVariance) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BatchedMaskingRuleVariance) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedMaskingRuleVariance]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_masking_rule_variance_validator() -> BatchedMaskingRuleVarianceValidator:
    return BatchedMaskingRuleVarianceValidator(
        rules=[BatchedMaskingRuleVarianceRequiredNameRule(message="batched masking rule variance needs this field"), BatchedMaskingRuleVarianceNameLengthRule(max_length=3600), BatchedMaskingRuleVarianceRequiredNotesRule(message="batched masking rule variance needs a value")],
    )


@dataclass
class BatchedMaskingRuleVarianceView:
    """How screens and exports show a batched masking rule variance."""

    code_text: str
    name_text: str
    score: str
    null_ratio: str
    expires_at_text: str
    notes: str
    status_label: str


def to_batched_masking_rule_variance_view(item: BatchedMaskingRuleVariance) -> BatchedMaskingRuleVarianceView:
    return BatchedMaskingRuleVarianceView(
        code_text=truncate(item.code, 64),
        name_text=truncate(item.name, 64),
        score=format(item.score, ".2f"),
        null_ratio=format(item.null_ratio, ".2f"),
        expires_at_text=str(item.expires_at),
        notes=item.notes,
        status_label=f"{item.status}".upper(),
    )


def to_batched_masking_rule_variance_views(
    items: list[BatchedMaskingRuleVariance],
) -> list[BatchedMaskingRuleVarianceView]:
    views: list[BatchedMaskingRuleVarianceView] = []
    for item in items:
        views.append(to_batched_masking_rule_variance_view(item))
    return views


def sum_batched_masking_rule_variance_view(view: BatchedMaskingRuleVarianceView) -> float:
    parsed_score = float(view.score)
    parsed_null_ratio = float(view.null_ratio)
    parsed_expires_at = int(view.expires_at_text)
    return parsed_score + parsed_null_ratio + float(parsed_expires_at)


@dataclass
class BatchedMaskingRuleVarianceReport:
    """Totals of batched masking rule variances by name."""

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


def build_batched_masking_rule_variance_report(
    title: str,
    items: list[BatchedMaskingRuleVariance],
    clock: Clock,
) -> BatchedMaskingRuleVarianceReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return BatchedMaskingRuleVarianceReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_batched_masking_rule_variance() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("batched-masking-rule-variance")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def batched_masking_rule_variance_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600
