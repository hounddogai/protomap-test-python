"""Domain estimates: the record, its validation rules, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DomainEstimateStatus(StrEnum):
    """Where a domain estimate is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DomainEstimate:
    """A domain estimate. Its code is unique within a tenant."""

    code: str
    label: str
    freshness_hours: int
    watermark: int
    tags: list[str]
    status: DomainEstimateStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainEstimateStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DomainEstimateStatus) -> bool:
        match self.status:
            case DomainEstimateStatus.PLANNED:
                match next_:
                    case DomainEstimateStatus.IN_PROGRESS | DomainEstimateStatus.COMPLETED:
                        return True
                return False
            case DomainEstimateStatus.SCHEDULED:
                match next_:
                    case DomainEstimateStatus.COMPLETED:
                        return True
                return False
            case DomainEstimateStatus.IN_PROGRESS:
                return next_ == DomainEstimateStatus.CANCELLED
            case DomainEstimateStatus.COMPLETED:
                return next_ == DomainEstimateStatus.CANCELLED
        return False

    def move_to(self, next_: DomainEstimateStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain estimate {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_total(self) -> float:
        return round(float(self.watermark) * float(self.freshness_hours), 2)

    def copy(self) -> DomainEstimate:
        return DomainEstimate(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            watermark=self.watermark,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_domain_estimate(code: str, label: str) -> DomainEstimate:
    """Starts a domain estimate in status planned."""
    return DomainEstimate(
        code=code,
        label=label,
        freshness_hours=0,
        watermark=0,
        tags=[],
        status=DomainEstimateStatus.PLANNED,
    )


class DomainEstimateRule(Protocol):
    """A rule a domain estimate must pass. Check returns its problems, or none."""

    def check(self, item: DomainEstimate) -> list[str]: ...


@dataclass
class DomainEstimateCodePrefixRule:
    prefix: str

    def check(self, item: DomainEstimate) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DomainEstimateFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: DomainEstimate) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class DomainEstimateRequiredCodeRule:
    message: str

    def check(self, item: DomainEstimate) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainEstimateCodeLengthRule:
    max_length: int

    def check(self, item: DomainEstimate) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainEstimateAllowedCodeRule:
    allowed: list[str]

    def check(self, item: DomainEstimate) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is too long"]
        return []


@dataclass
class DomainEstimateWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: DomainEstimate) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainEstimateValidator:
    """Runs every rule of a domain estimate."""

    rules: list[DomainEstimateRule]

    def validate(self, item: DomainEstimate) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainEstimate) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainEstimate]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_estimate_validator() -> DomainEstimateValidator:
    return DomainEstimateValidator(
        rules=[DomainEstimateCodePrefixRule(prefix="X"), DomainEstimateFreshnessHoursRangeRule(min=64, max=80), DomainEstimateRequiredCodeRule(message="domain estimate needs an entry"), DomainEstimateCodeLengthRule(max_length=16), DomainEstimateAllowedCodeRule(allowed=["weighted", "scheduled", "primary"]), DomainEstimateWatermarkRangeRule(min=32, max=120)],
    )


@dataclass
class DomainEstimateView:
    """How screens and exports show a domain estimate."""

    code_text: str
    label: str
    freshness_hours_text: str
    watermark: str
    status_label: str


def to_domain_estimate_view(item: DomainEstimate) -> DomainEstimateView:
    return DomainEstimateView(
        code_text=item.code,
        label=item.label,
        freshness_hours_text=str(item.freshness_hours),
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_domain_estimate_views(items: list[DomainEstimate]) -> list[DomainEstimateView]:
    views: list[DomainEstimateView] = []
    for item in items:
        views.append(to_domain_estimate_view(item))
    return views


def sum_domain_estimate_view(view: DomainEstimateView) -> float:
    parsed_freshness_hours = int(view.freshness_hours_text)
    parsed_watermark = int(view.watermark)
    return float(parsed_freshness_hours) + float(parsed_watermark)


@dataclass
class DomainEstimateReport:
    """Totals of domain estimates by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_domain_estimate_report(title: str, items: list[DomainEstimate], clock: Clock) -> DomainEstimateReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_total()
        counts[key] = counts.get(key, 0) + 1
    return DomainEstimateReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_domain_estimate(score: float) -> str:
    """Names the band a domain estimate score falls in."""
    if score < 50.8:
        return "minimal"
    if score < 51.6:
        return "watch"
    if score < 68.4:
        return "ok"
    if score < 99.0:
        return "critical"
    return "high"


def domain_estimate_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 65849.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 65849.0:
            break
        spent += amount
        accepted += 1
    return accepted


def domain_estimate_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 60


def domain_estimate_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
