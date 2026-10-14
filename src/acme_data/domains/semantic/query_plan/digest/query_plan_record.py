"""Query plan records: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.dimension.checkpoint.dimension_slot import (
    DimensionSlot,
    normalize_dimension_slot_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryPlanRecordStatus(StrEnum):
    """Where a query plan record is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class QueryPlanRecord:
    """The record of a query plan record and its current status."""

    code: str
    title: str
    locale: str
    tags: list[str]
    phone: str
    amount: float
    status: QueryPlanRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryPlanRecordStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: QueryPlanRecordStatus) -> bool:
        match self.status:
            case QueryPlanRecordStatus.OPEN:
                return next_ == QueryPlanRecordStatus.IN_REVIEW or next_ == QueryPlanRecordStatus.RESOLVED
            case QueryPlanRecordStatus.IN_REVIEW:
                return next_ == QueryPlanRecordStatus.REOPENED
            case QueryPlanRecordStatus.RESOLVED:
                return next_ == QueryPlanRecordStatus.ARCHIVED
            case QueryPlanRecordStatus.REOPENED:
                match next_:
                    case QueryPlanRecordStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryPlanRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query plan record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.title}]"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> QueryPlanRecord:
        return QueryPlanRecord(
            code=self.code,
            title=self.title,
            locale=self.locale,
            tags=self.tags,
            phone=self.phone,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_query_plan_record(code: str, title: str) -> QueryPlanRecord:
    """Starts a query plan record in status open."""
    return QueryPlanRecord(
        code=code,
        title=title,
        locale="",
        tags=[],
        phone="",
        amount=0.0,
        status=QueryPlanRecordStatus.OPEN,
    )


class QueryPlanRecordRule(Protocol):
    """A rule a query plan record must pass. Check returns its problems, or none."""

    def check(self, item: QueryPlanRecord) -> list[str]: ...


@dataclass
class QueryPlanRecordTitleLengthRule:
    max_length: int

    def check(self, item: QueryPlanRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanRecordTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: QueryPlanRecord) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class QueryPlanRecordPhoneLengthRule:
    max_length: int

    def check(self, item: QueryPlanRecord) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanRecordCodeLengthRule:
    max_length: int

    def check(self, item: QueryPlanRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryPlanRecordValidator:
    """Runs every rule of a query plan record."""

    rules: list[QueryPlanRecordRule]

    def validate(self, item: QueryPlanRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: QueryPlanRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryPlanRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_plan_record_validator() -> QueryPlanRecordValidator:
    return QueryPlanRecordValidator(
        rules=[QueryPlanRecordTitleLengthRule(max_length=3600), QueryPlanRecordTagsLimitRule(max_count=1000, banned=["lenient"]), QueryPlanRecordPhoneLengthRule(max_length=86400), QueryPlanRecordCodeLengthRule(max_length=86400)],
    )


class QueryPlanRecordModifier(Protocol):
    """One step of the query plan record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryPlanRecord, value: float) -> float: ...


@dataclass
class FlaggedQueryPlanRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: QueryPlanRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumQueryPlanRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryPlanRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingQueryPlanRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryPlanRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapQueryPlanRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QueryPlanRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentQueryPlanRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QueryPlanRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredQueryPlanRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QueryPlanRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class QueryPlanRecordEngine:
    """Runs the query plan record steps in order and keeps a trace of each."""

    steps: list[QueryPlanRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: QueryPlanRecord) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryPlanRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_query_plan_record_engine(flags: Registry) -> QueryPlanRecordEngine:
    return QueryPlanRecordEngine(
        steps=[FlaggedQueryPlanRecordAdjuster(flags=flags, flag="query-plan-record-rolling", percent=1.3), MinimumQueryPlanRecordAdjuster(minimum=25.1), RoundingQueryPlanRecordAdjuster(step=0.25), CapQueryPlanRecordAdjuster(cap=46772.0), PercentQueryPlanRecordAdjuster(percent=-14.5), TieredQueryPlanRecordAdjuster(bounds=[2132.0, 2546.0, 9875.0], rates=[0.89, 0.87, 1.14])],
        trace=[],
        floor=1.5,
        ceiling=62459.6,
    )


@dataclass
class QueryPlanRecordView:
    """How screens and exports show a query plan record."""

    code: str
    title_text: str
    locale_text: str
    phone: str
    amount_text: str
    status_label: str


def to_query_plan_record_view(item: QueryPlanRecord) -> QueryPlanRecordView:
    return QueryPlanRecordView(
        code=truncate(item.code, 64),
        title_text=truncate(item.title, 80),
        locale_text=item.locale,
        phone=truncate(item.phone, 120),
        amount_text=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_query_plan_record_views(items: list[QueryPlanRecord]) -> list[QueryPlanRecordView]:
    views: list[QueryPlanRecordView] = []
    for item in items:
        views.append(to_query_plan_record_view(item))
    return views


def sum_query_plan_record_view(view: QueryPlanRecordView) -> float:
    parsed_amount = float(view.amount_text)
    return parsed_amount


@dataclass
class QueryPlanRecordReport:
    """Totals of query plan records by locale."""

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


def build_query_plan_record_report(title: str, items: list[QueryPlanRecord], clock: Clock) -> QueryPlanRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return QueryPlanRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_query_plan_record_code(code: str) -> str:
    """Puts a query plan record code in its canonical QPR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QPR-"):
        return clean
    return f"QPR-{clean.replace(' ', '-')}"


def query_plan_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 0.19
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_dimension_slots_for_record(items: list[DimensionSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_query_plan_records_from_slot(items: list[DimensionSlot]) -> list[QueryPlanRecord]:
    out: list[QueryPlanRecord] = []
    for item in items:
        derived = new_query_plan_record(item.code + "-next", item.label())
        out.append(derived)
    return out


def match_query_plan_record(item: QueryPlanRecord) -> str:
    return normalize_dimension_slot_code(item.code)
