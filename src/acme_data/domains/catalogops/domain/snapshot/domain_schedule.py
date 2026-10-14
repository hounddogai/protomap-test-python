"""Domain schedules: the record, its validation rules, views, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.glossary_term.summary.weighted_glossary_term_baseline import (
    WeightedGlossaryTermBaseline,
    weighted_glossary_term_baseline_weight,
)
from acme_data.kit.numbers import clamp
from acme_data.kit.text import normalize


class DomainScheduleStatus(StrEnum):
    """Where a domain schedule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class DomainSchedule:
    """One domain schedule, with what the planners need to act on it."""

    code: str
    title: str
    freshness_hours: int
    archived: bool
    currency: str
    score: float
    revision: int
    status: DomainScheduleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DomainScheduleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: DomainScheduleStatus) -> bool:
        match self.status:
            case DomainScheduleStatus.PROPOSED:
                match next_:
                    case DomainScheduleStatus.APPROVED | DomainScheduleStatus.REJECTED:
                        return True
                return False
            case DomainScheduleStatus.APPROVED:
                match next_:
                    case DomainScheduleStatus.WITHDRAWN:
                        return True
                return False
            case DomainScheduleStatus.REJECTED:
                return next_ == DomainScheduleStatus.WITHDRAWN
        return False

    def move_to(self, next_: DomainScheduleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"domain schedule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} / {self.title}"

    def net_exposure(self) -> float:
        return round(self.score * float(self.freshness_hours), 2)

    def copy(self) -> DomainSchedule:
        return DomainSchedule(
            code=self.code,
            title=self.title,
            freshness_hours=self.freshness_hours,
            archived=self.archived,
            currency=self.currency,
            score=self.score,
            revision=self.revision,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_domain_schedule(code: str, title: str) -> DomainSchedule:
    """Starts a domain schedule in status proposed."""
    return DomainSchedule(
        code=code,
        title=title,
        freshness_hours=0,
        archived=False,
        currency="",
        score=0.0,
        revision=0,
        status=DomainScheduleStatus.PROPOSED,
    )


class DomainScheduleRule(Protocol):
    """A rule a domain schedule must pass. Check returns its problems, or none."""

    def check(self, item: DomainSchedule) -> list[str]: ...


@dataclass
class DomainScheduleRequiredTitleRule:
    message: str

    def check(self, item: DomainSchedule) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainScheduleFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: DomainSchedule) -> list[str]:
        value = item.freshness_hours
        if value < self.min or value > self.max:
            return [f"freshness hours {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainScheduleRequiredCurrencyRule:
    message: str

    def check(self, item: DomainSchedule) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class DomainScheduleScoreRangeRule:
    min: float
    max: float

    def check(self, item: DomainSchedule) -> list[str]:
        value = item.score
        if value < self.min or value > self.max:
            return [f"score {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DomainScheduleCurrencyLengthRule:
    max_length: int

    def check(self, item: DomainSchedule) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DomainScheduleCodePrefixRule:
    prefix: str

    def check(self, item: DomainSchedule) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class DomainScheduleValidator:
    """Runs every rule of a domain schedule."""

    rules: list[DomainScheduleRule]

    def validate(self, item: DomainSchedule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DomainSchedule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DomainSchedule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_domain_schedule_validator() -> DomainScheduleValidator:
    return DomainScheduleValidator(
        rules=[DomainScheduleRequiredTitleRule(message="domain schedule needs an entry"), DomainScheduleFreshnessHoursRangeRule(min=80, max=1000), DomainScheduleRequiredCurrencyRule(message="domain schedule needs a value"), DomainScheduleScoreRangeRule(min=0.3, max=4690.8), DomainScheduleCurrencyLengthRule(max_length=32), DomainScheduleCodePrefixRule(prefix="OPS")],
    )


@dataclass
class DomainScheduleView:
    """How screens and exports show a domain schedule."""

    code_text: str
    title_text: str
    freshness_hours: str
    archived: str
    currency: str
    score: str
    revision: str
    status_label: str


def to_domain_schedule_view(item: DomainSchedule) -> DomainScheduleView:
    return DomainScheduleView(
        code_text=item.code,
        title_text=item.title,
        freshness_hours=str(item.freshness_hours),
        archived=f"{item.archived}",
        currency=item.currency,
        score=format(item.score, ".2f"),
        revision=str(item.revision),
        status_label=f"{item.status}".upper(),
    )


def to_domain_schedule_views(items: list[DomainSchedule]) -> list[DomainScheduleView]:
    views: list[DomainScheduleView] = []
    for item in items:
        views.append(to_domain_schedule_view(item))
    return views


def sum_domain_schedule_view(view: DomainScheduleView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_score = float(view.score)
    parsed_revision = int(view.revision)
    return float(parsed_freshness_hours) + parsed_score + float(parsed_revision)


def classify_domain_schedule(score: float) -> str:
    """Names the band a domain schedule score falls in."""
    if score < 8.1:
        return "watch"
    if score < 36.6:
        return "low"
    if score < 41.9:
        return "minimal"
    return "ok"


def domain_schedule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.83
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def summarize_weighted_glossary_term_baselines_for_schedule(
    items: list[WeightedGlossaryTermBaseline],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_exposure()
    return totals


def derive_domain_schedules_from_baseline(items: list[WeightedGlossaryTermBaseline]) -> list[DomainSchedule]:
    out: list[DomainSchedule] = []
    for item in items:
        derived = new_domain_schedule(item.code + "-next", item.label())
        out.append(derived)
    return out


def apply_domain_schedule(item: DomainSchedule) -> float:
    return weighted_glossary_term_baseline_weight(6, True)
