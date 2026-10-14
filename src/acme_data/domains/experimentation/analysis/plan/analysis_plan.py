"""Analysis plans: the record, its validation rules, views, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.experimentation.guardrail.checkpoint.guardrail_schedule import (
    GuardrailSchedule,
    normalize_guardrail_schedule_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class AnalysisPlanStatus(StrEnum):
    """Where a analysis plan is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class AnalysisPlan:
    """One analysis plan, with what the planners need to act on it."""

    code: str
    label: str
    margin: float
    external_ref: str
    expires_at: int
    locale: str
    description: str
    batch_size: int
    currency: str
    phone: str
    status: AnalysisPlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AnalysisPlanStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: AnalysisPlanStatus) -> bool:
        match self.status:
            case AnalysisPlanStatus.REQUESTED:
                return next_ == AnalysisPlanStatus.EXPIRED
            case AnalysisPlanStatus.GRANTED:
                return next_ == AnalysisPlanStatus.REVOKED or next_ == AnalysisPlanStatus.EXPIRED
            case AnalysisPlanStatus.REVOKED:
                return next_ == AnalysisPlanStatus.EXPIRED
        return False

    def move_to(self, next_: AnalysisPlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"analysis plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def net_total(self) -> float:
        return round(self.margin * float(self.batch_size), 2)

    def copy(self) -> AnalysisPlan:
        return AnalysisPlan(
            code=self.code,
            label=self.label,
            margin=self.margin,
            external_ref=self.external_ref,
            expires_at=self.expires_at,
            locale=self.locale,
            description=self.description,
            batch_size=self.batch_size,
            currency=self.currency,
            phone=self.phone,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_analysis_plan(code: str, label: str) -> AnalysisPlan:
    """Starts a analysis plan in status requested."""
    return AnalysisPlan(
        code=code,
        label=label,
        margin=0.0,
        external_ref="",
        expires_at=0,
        locale="",
        description="",
        batch_size=0,
        currency="",
        phone="",
        status=AnalysisPlanStatus.REQUESTED,
    )


class AnalysisPlanRule(Protocol):
    """A rule a analysis plan must pass. Check returns its problems, or none."""

    def check(self, item: AnalysisPlan) -> list[str]: ...


@dataclass
class AnalysisPlanExternalRefLengthRule:
    max_length: int

    def check(self, item: AnalysisPlan) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AnalysisPlanMarginRangeRule:
    min: float
    max: float

    def check(self, item: AnalysisPlan) -> list[str]:
        value = item.margin
        problems: list[str] = []
        if value < self.min:
            problems.append(f"margin {value} is below {self.min}")
        if value > self.max:
            problems.append(f"margin {value} is above {self.max}")
        return problems


@dataclass
class AnalysisPlanRequiredLabelRule:
    message: str

    def check(self, item: AnalysisPlan) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisPlanBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: AnalysisPlan) -> list[str]:
        value = item.batch_size
        if value < self.min or value > self.max:
            return [f"batch size {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AnalysisPlanCodePrefixRule:
    prefix: str

    def check(self, item: AnalysisPlan) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AnalysisPlanRequiredLocaleRule:
    message: str

    def check(self, item: AnalysisPlan) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class AnalysisPlanValidator:
    """Runs every rule of a analysis plan."""

    rules: list[AnalysisPlanRule]

    def validate(self, item: AnalysisPlan) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AnalysisPlan) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AnalysisPlan]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_analysis_plan_validator() -> AnalysisPlanValidator:
    return AnalysisPlanValidator(
        rules=[AnalysisPlanExternalRefLengthRule(max_length=80), AnalysisPlanMarginRangeRule(min=4.9, max=670.0), AnalysisPlanRequiredLabelRule(message="analysis plan needs this field"), AnalysisPlanBatchSizeRangeRule(min=80, max=255), AnalysisPlanCodePrefixRule(prefix="ACM"), AnalysisPlanRequiredLocaleRule(message="analysis plan needs a value")],
    )


@dataclass
class AnalysisPlanView:
    """How screens and exports show a analysis plan."""

    code: str
    label: str
    margin: str
    external_ref: str
    expires_at_text: str
    locale_text: str
    description_text: str
    batch_size: str
    currency: str
    phone: str
    status_label: str


def to_analysis_plan_view(item: AnalysisPlan) -> AnalysisPlanView:
    return AnalysisPlanView(
        code=item.code,
        label=item.label,
        margin=format(item.margin, ".2f"),
        external_ref=item.external_ref,
        expires_at_text=str(item.expires_at),
        locale_text=truncate(item.locale, 64),
        description_text=item.description,
        batch_size=str(item.batch_size),
        currency=item.currency,
        phone=item.phone,
        status_label=f"{item.status}".upper(),
    )


def to_analysis_plan_views(items: list[AnalysisPlan]) -> list[AnalysisPlanView]:
    views: list[AnalysisPlanView] = []
    for item in items:
        views.append(to_analysis_plan_view(item))
    return views


def sum_analysis_plan_view(view: AnalysisPlanView) -> float:
    parsed_margin = float(view.margin)
    parsed_expires_at = int(view.expires_at_text)
    parsed_batch_size = int(view.batch_size)
    return parsed_margin + float(parsed_expires_at) + float(parsed_batch_size)


@dataclass
class AnalysisPlanReport:
    """Totals of analysis plans by locale."""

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


def build_analysis_plan_report(title: str, items: list[AnalysisPlan], clock: Clock) -> AnalysisPlanReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_total()
        counts[key] = counts.get(key, 0) + 1
    return AnalysisPlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def analysis_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_analysis_plan(score: float) -> str:
    """Names the band a analysis plan score falls in."""
    if score < 7.6:
        return "ok"
    if score < 21.7:
        return "minimal"
    if score < 71.5:
        return "watch"
    return "critical"


def merge_analysis_plan_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_guardrail_schedules_for_plan(items: list[GuardrailSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_analysis_plans_from_schedule(items: list[GuardrailSchedule]) -> list[AnalysisPlan]:
    out: list[AnalysisPlan] = []
    for item in items:
        derived = new_analysis_plan(item.code + "-next", item.label())
        out.append(derived)
    return out


def normalize_analysis_plan(item: AnalysisPlan) -> str:
    return normalize_guardrail_schedule_code(item.code)
