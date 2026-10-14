"""Strict metric rules: the record, its validation rules, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictMetricRuleStatus(StrEnum):
    """Where a strict metric rule is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictMetricRule:
    """A strict metric rule. Its code is unique within a tenant."""

    code: str
    label: str
    checksum: str
    rate: float
    revision: int
    pinned: bool
    owner_id: str
    schema_version: int
    locale: str
    amount: float
    status: StrictMetricRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMetricRuleStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictMetricRuleStatus) -> bool:
        match self.status:
            case StrictMetricRuleStatus.DRAFT:
                match next_:
                    case StrictMetricRuleStatus.ACTIVE:
                        return True
                return False
            case StrictMetricRuleStatus.PENDING:
                match next_:
                    case StrictMetricRuleStatus.CLOSED:
                        return True
                return False
            case StrictMetricRuleStatus.ACTIVE:
                return next_ == StrictMetricRuleStatus.SUSPENDED
            case StrictMetricRuleStatus.SUSPENDED:
                match next_:
                    case StrictMetricRuleStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictMetricRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict metric rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def display_label(self) -> str:
        return f"{'strict metric rule'} {self.code}"

    def weighted_volume(self) -> float:
        return round(self.amount + self.rate, 2)

    def copy(self) -> StrictMetricRule:
        return StrictMetricRule(
            code=self.code,
            label=self.label,
            checksum=self.checksum,
            rate=self.rate,
            revision=self.revision,
            pinned=self.pinned,
            owner_id=self.owner_id,
            schema_version=self.schema_version,
            locale=self.locale,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_strict_metric_rule(code: str, label: str) -> StrictMetricRule:
    """Starts a strict metric rule in status draft."""
    return StrictMetricRule(
        code=code,
        label=label,
        checksum="",
        rate=0.0,
        revision=0,
        pinned=False,
        owner_id="",
        schema_version=0,
        locale="",
        amount=0.0,
        status=StrictMetricRuleStatus.DRAFT,
    )


class StrictMetricRuleRule(Protocol):
    """A rule a strict metric rule must pass. Check returns its problems, or none."""

    def check(self, item: StrictMetricRule) -> list[str]: ...


@dataclass
class StrictMetricRuleLabelLengthRule:
    max_length: int

    def check(self, item: StrictMetricRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMetricRuleAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: StrictMetricRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is too long"]
        return []


@dataclass
class StrictMetricRuleCodePrefixRule:
    prefix: str

    def check(self, item: StrictMetricRule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class StrictMetricRuleRateRangeRule:
    min: float
    max: float

    def check(self, item: StrictMetricRule) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictMetricRuleCodeLengthRule:
    max_length: int

    def check(self, item: StrictMetricRule) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictMetricRuleValidator:
    """Runs every rule of a strict metric rule."""

    rules: list[StrictMetricRuleRule]

    def validate(self, item: StrictMetricRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: StrictMetricRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictMetricRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_metric_rule_validator() -> StrictMetricRuleValidator:
    return StrictMetricRuleValidator(
        rules=[StrictMetricRuleLabelLengthRule(max_length=120), StrictMetricRuleAllowedLocaleRule(allowed=["default", "scheduled"]), StrictMetricRuleCodePrefixRule(prefix="OPS"), StrictMetricRuleRateRangeRule(min=5.9, max=2033.7), StrictMetricRuleCodeLengthRule(max_length=64)],
    )


@dataclass
class StrictMetricRuleReport:
    """Totals of strict metric rules by locale."""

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


def build_strict_metric_rule_report(
    title: str,
    items: list[StrictMetricRule],
    clock: Clock,
) -> StrictMetricRuleReport:
    groups: dict[str, list[StrictMetricRule]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictMetricRule] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_volume()), 2)
        counts[key] = len(members)
    return StrictMetricRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_metric_rule_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def strict_metric_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600
