"""Incident records: the record, its validation rules, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.profile.tier.profile_request import normalize_profile_request_code
from acme_data.domains.quality.profile.tier.profile_tier import ProfileTier
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IncidentRecordStatus(StrEnum):
    """Where a incident record is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class IncidentRecord:
    """A incident record as the incident team keeps it."""

    code: str
    title: str
    locale: str
    margin: float
    discount: float
    contact_email: str
    bytes_scanned: int
    minimum: float
    approved: bool
    sequence: int
    status: IncidentRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IncidentRecordStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: IncidentRecordStatus) -> bool:
        match self.status:
            case IncidentRecordStatus.CREATED:
                match next_:
                    case IncidentRecordStatus.VALIDATED | IncidentRecordStatus.RETIRED:
                        return True
                return False
            case IncidentRecordStatus.VALIDATED:
                return next_ == IncidentRecordStatus.RETIRED
            case IncidentRecordStatus.PUBLISHED:
                match next_:
                    case IncidentRecordStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: IncidentRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"incident record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'incident record'} {self.code}"

    def effective_load(self) -> float:
        return round(float(self.bytes_scanned) + self.minimum, 2)

    def copy(self) -> IncidentRecord:
        return IncidentRecord(
            code=self.code,
            title=self.title,
            locale=self.locale,
            margin=self.margin,
            discount=self.discount,
            contact_email=self.contact_email,
            bytes_scanned=self.bytes_scanned,
            minimum=self.minimum,
            approved=self.approved,
            sequence=self.sequence,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_incident_record(code: str, title: str) -> IncidentRecord:
    """Starts a incident record in status created."""
    return IncidentRecord(
        code=code,
        title=title,
        locale="",
        margin=0.0,
        discount=0.0,
        contact_email="",
        bytes_scanned=0,
        minimum=0.0,
        approved=False,
        sequence=0,
        status=IncidentRecordStatus.CREATED,
    )


class IncidentRecordRule(Protocol):
    """A rule a incident record must pass. Check returns its problems, or none."""

    def check(self, item: IncidentRecord) -> list[str]: ...


@dataclass
class IncidentRecordAllowedLocaleRule:
    allowed: list[str]

    def check(self, item: IncidentRecord) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.locale) in self.allowed:
            return [f"locale {item.locale} is too long"]
        return []


@dataclass
class IncidentRecordTitleLengthRule:
    max_length: int

    def check(self, item: IncidentRecord) -> list[str]:
        size = len(item.title)
        if size > self.max_length:
            return [f"title is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IncidentRecordMinimumRangeRule:
    min: float
    max: float

    def check(self, item: IncidentRecord) -> list[str]:
        value = item.minimum
        if value < self.min or value > self.max:
            return [f"minimum {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentRecordMarginRangeRule:
    min: float
    max: float

    def check(self, item: IncidentRecord) -> list[str]:
        value = item.margin
        if value < self.min or value > self.max:
            return [f"margin {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class IncidentRecordValidator:
    """Runs every rule of a incident record."""

    rules: list[IncidentRecordRule]

    def validate(self, item: IncidentRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: IncidentRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IncidentRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_incident_record_validator() -> IncidentRecordValidator:
    return IncidentRecordValidator(
        rules=[IncidentRecordAllowedLocaleRule(allowed=["legacy", "rolling"]), IncidentRecordTitleLengthRule(max_length=64), IncidentRecordMinimumRangeRule(min=9.0, max=2797.7), IncidentRecordMarginRangeRule(min=9.1, max=3871.4)],
    )


class IncidentRecordModifier(Protocol):
    """One step of the incident record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IncidentRecord, value: float) -> float: ...


@dataclass
class PercentIncidentRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IncidentRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LocaleIncidentRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: IncidentRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingIncidentRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IncidentRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapIncidentRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IncidentRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumIncidentRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IncidentRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class IncidentRecordEngine:
    """Runs the incident record steps in order and keeps a trace of each."""

    steps: list[IncidentRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: IncidentRecord) -> float:
        current = item.effective_load()
        self.trace = []
        for index in range(len(self.steps)):
            step = self.steps[index]
            before = current
            current = step.adjust(item, current)
            if before != current:
                self.trace.append(f"{index + 1}. {step.describe()} changed {before} to {current}")
        if current < self.floor:
            return self.floor
        if current > self.ceiling:
            return self.ceiling
        return current

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[IncidentRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_incident_record_engine() -> IncidentRecordEngine:
    return IncidentRecordEngine(
        steps=[PercentIncidentRecordAdjuster(percent=-7.0), LocaleIncidentRecordAdjuster(factors={"west": 0.7, "central": 1.4}), RoundingIncidentRecordAdjuster(step=5.0), CapIncidentRecordAdjuster(cap=38943.0), MinimumIncidentRecordAdjuster(minimum=27.6)],
        trace=[],
        floor=4.3,
        ceiling=40738.3,
    )


@dataclass
class IncidentRecordView:
    """How screens and exports show a incident record."""

    code: str
    title: str
    locale_text: str
    margin: str
    discount: str
    contact_email_text: str
    bytes_scanned: str
    minimum_text: str
    approved_text: str
    sequence: str
    status_label: str


def to_incident_record_view(item: IncidentRecord) -> IncidentRecordView:
    return IncidentRecordView(
        code=truncate(item.code, 40),
        title=item.title,
        locale_text=item.locale,
        margin=format(item.margin, ".2f"),
        discount=format(item.discount, ".2f"),
        contact_email_text=truncate(item.contact_email, 80),
        bytes_scanned=str(item.bytes_scanned),
        minimum_text=format(item.minimum, ".2f"),
        approved_text=f"{item.approved}",
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_incident_record_views(items: list[IncidentRecord]) -> list[IncidentRecordView]:
    views: list[IncidentRecordView] = []
    for item in items:
        views.append(to_incident_record_view(item))
    return views


def sum_incident_record_view(view: IncidentRecordView) -> float:
    parsed_margin = float(view.margin)
    parsed_discount = float(view.discount)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return parsed_margin + parsed_discount + float(parsed_bytes_scanned)


@dataclass
class IncidentRecordReport:
    """Totals of incident records by locale."""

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


def build_incident_record_report(title: str, items: list[IncidentRecord], clock: Clock) -> IncidentRecordReport:
    groups: dict[str, list[IncidentRecord]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IncidentRecord] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return IncidentRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def incident_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 3600


def classify_incident_record(score: float) -> str:
    """Names the band a incident record score falls in."""
    if score < 35.2:
        return "high"
    if score < 35.5:
        return "watch"
    return "elevated"


def incident_record_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_profile_tiers_for_record(items: list[ProfileTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_incident_records_from_tier(items: list[ProfileTier]) -> list[IncidentRecord]:
    out: list[IncidentRecord] = []
    for item in items:
        derived = new_incident_record(item.code + "-next", item.label())
        out.append(derived)
    return out


def resolve_incident_record(item: IncidentRecord) -> str:
    return normalize_profile_request_code(item.code)
