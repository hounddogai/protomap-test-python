"""Domain templates: the record, its validation rules, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.snapshot.domain_schedule import classify_domain_schedule
from acme_data.domains.catalogops.domain.snapshot.manual_domain_snapshot import ManualDomainSnapshot
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DomainTemplateStatus(StrEnum):
    """Where a domain template is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DomainTemplate:
    """A domain template as the domain team keeps it."""

    code: str
    label: str
    partition: str
    budget: float
    attempts: int
    starts_at: int
    retries: int
    row_count: int
    approved: bool
    country: str
    ratio: float
    status: DomainTemplateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainTemplateStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DomainTemplateStatus) -> bool:
        match self.status:
            case DomainTemplateStatus.PROPOSED:
                match next_:
                    case DomainTemplateStatus.APPROVED:
                        return True
                return False
            case DomainTemplateStatus.APPROVED:
                return next_ == DomainTemplateStatus.REJECTED or next_ == DomainTemplateStatus.WITHDRAWN
            case DomainTemplateStatus.REJECTED:
                return next_ == DomainTemplateStatus.WITHDRAWN
        return False

    def move_to(self, next_: DomainTemplateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain template {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_load(self) -> float:
        return round(float(self.attempts) + self.ratio, 2)

    def copy(self) -> DomainTemplate:
        return DomainTemplate(
            code=self.code,
            label=self.label,
            partition=self.partition,
            budget=self.budget,
            attempts=self.attempts,
            starts_at=self.starts_at,
            retries=self.retries,
            row_count=self.row_count,
            approved=self.approved,
            country=self.country,
            ratio=self.ratio,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_domain_template(code: str, label: str) -> DomainTemplate:
    """Starts a domain template in status proposed."""
    return DomainTemplate(
        code=code,
        label=label,
        partition="",
        budget=0.0,
        attempts=0,
        starts_at=0,
        retries=0,
        row_count=0,
        approved=False,
        country="",
        ratio=0.0,
        status=DomainTemplateStatus.PROPOSED,
    )


class DomainTemplateRule(Protocol):
    """A rule a domain template must pass. Check returns its problems, or none."""

    def check(self, item: DomainTemplate) -> list[str]: ...


@dataclass
class DomainTemplateRequiredPartitionRule:
    message: str

    def check(self, item: DomainTemplate) -> list[str]:
        if item.partition.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainTemplateAttemptsRangeRule:
    min: int
    max: int

    def check(self, item: DomainTemplate) -> list[str]:
        value = item.attempts
        problems: list[str] = []
        if value < self.min:
            problems.append(f"attempts {value} is below {self.min}")
        if value > self.max:
            problems.append(f"attempts {value} is above {self.max}")
        return problems


@dataclass
class DomainTemplateCountryLengthRule:
    max_length: int

    def check(self, item: DomainTemplate) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainTemplateValidator:
    """Runs every rule of a domain template."""

    rules: list[DomainTemplateRule]

    def validate(self, item: DomainTemplate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainTemplate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainTemplate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_template_validator() -> DomainTemplateValidator:
    return DomainTemplateValidator(
        rules=[DomainTemplateRequiredPartitionRule(message="domain template needs this field"), DomainTemplateAttemptsRangeRule(min=16, max=86400), DomainTemplateCountryLengthRule(max_length=80)],
    )


class DomainTemplateAdjuster(Protocol):
    """One step of the domain template calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DomainTemplate, value: float) -> float: ...


@dataclass
class CapDomainTemplateAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DomainTemplate, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDomainTemplateAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DomainTemplate, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class DomainTemplateAttemptsOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus attempts times {self.weight}"

    def adjust(self, item: DomainTemplate, value: float) -> float:
        return value + float(item.attempts) * self.weight


@dataclass
class DomainTemplateEngine:
    """Runs the domain template steps in order and keeps a trace of each."""

    steps: list[DomainTemplateAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DomainTemplate) -> float:
        current = item.projected_load()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DomainTemplate]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_domain_template_engine() -> DomainTemplateEngine:
    return DomainTemplateEngine(
        steps=[CapDomainTemplateAdjuster(cap=553.0), RoundingDomainTemplateAdjuster(step=0.1), DomainTemplateAttemptsOffsetAdjuster(weight=0.4)],
        trace=[],
        floor=4.5,
        ceiling=49516.8,
    )


@dataclass
class DomainTemplateView:
    """How screens and exports show a domain template."""

    code: str
    label: str
    partition: str
    budget_text: str
    attempts: str
    starts_at: str
    retries: str
    row_count: str
    approved: str
    country: str
    ratio: str
    status_label: str


def to_domain_template_view(item: DomainTemplate) -> DomainTemplateView:
    return DomainTemplateView(
        code=item.code,
        label=item.label,
        partition=item.partition,
        budget_text=format(item.budget, ".2f"),
        attempts=str(item.attempts),
        starts_at=str(item.starts_at),
        retries=str(item.retries),
        row_count=str(item.row_count),
        approved=f"{item.approved}",
        country=truncate(item.country, 120),
        ratio=format(item.ratio, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_domain_template_views(items: list[DomainTemplate]) -> list[DomainTemplateView]:
    views: list[DomainTemplateView] = []
    for item in items:
        views.append(to_domain_template_view(item))
    return views


def sum_domain_template_view(view: DomainTemplateView) -> float:
    parsed_budget = float(view.budget_text)
    parsed_attempts = int(view.attempts)
    parsed_starts_at = int(view.starts_at)
    return parsed_budget + float(parsed_attempts) + float(parsed_starts_at)


@dataclass
class DomainTemplateReport:
    """Totals of domain templates by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_domain_template_report(title: str, items: list[DomainTemplate], clock: Clock) -> DomainTemplateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_load()
        counts[key] = counts.get(key, 0) + 1
    return DomainTemplateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_domain_template_code(code: str) -> str:
    """Puts a domain template code in its canonical DT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("DT-"):
        return clean
    return f"DT-{clean.replace(' ', '-')}"


def domain_template_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 18610.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 18610.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_manual_domain_snapshots_for_template(items: list[ManualDomainSnapshot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_domain_templates_from_snapshot(items: list[ManualDomainSnapshot]) -> list[DomainTemplate]:
    out: list[DomainTemplate] = []
    for item in items:
        derived = new_domain_template(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def merge_domain_template(item: DomainTemplate) -> str:
    return classify_domain_schedule(item.projected_load())
