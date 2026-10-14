"""Classification audits: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ClassificationAuditStatus(StrEnum):
    """Where a classification audit is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ClassificationAudit:
    """A classification audit. Its code is unique within a tenant."""

    code: str
    label: str
    retries: int
    phone: str
    country: str
    status: ClassificationAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ClassificationAuditStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ClassificationAuditStatus) -> bool:
        match self.status:
            case ClassificationAuditStatus.REQUESTED:
                return next_ == ClassificationAuditStatus.GRANTED or next_ == ClassificationAuditStatus.EXPIRED
            case ClassificationAuditStatus.GRANTED:
                match next_:
                    case ClassificationAuditStatus.REVOKED | ClassificationAuditStatus.EXPIRED:
                        return True
                return False
            case ClassificationAuditStatus.REVOKED:
                return next_ == ClassificationAuditStatus.EXPIRED
        return False

    def move_to(self, next_: ClassificationAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"classification audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'classification audit'} {self.code}"

    def measured_value(self) -> float:
        return float(self.retries)

    def copy(self) -> ClassificationAudit:
        return ClassificationAudit(
            code=self.code,
            label=self.label,
            retries=self.retries,
            phone=self.phone,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_classification_audit(code: str, label: str) -> ClassificationAudit:
    """Starts a classification audit in status requested."""
    return ClassificationAudit(
        code=code,
        label=label,
        retries=0,
        phone="",
        country="",
        status=ClassificationAuditStatus.REQUESTED,
    )


class ClassificationAuditRule(Protocol):
    """A rule a classification audit must pass. Check returns its problems, or none."""

    def check(self, item: ClassificationAudit) -> list[str]: ...


@dataclass
class ClassificationAuditRequiredLabelRule:
    message: str

    def check(self, item: ClassificationAudit) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationAuditRetriesRangeRule:
    min: int
    max: int

    def check(self, item: ClassificationAudit) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class ClassificationAuditRequiredPhoneRule:
    message: str

    def check(self, item: ClassificationAudit) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class ClassificationAuditValidator:
    """Runs every rule of a classification audit."""

    rules: list[ClassificationAuditRule]

    def validate(self, item: ClassificationAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ClassificationAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ClassificationAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_classification_audit_validator() -> ClassificationAuditValidator:
    return ClassificationAuditValidator(
        rules=[ClassificationAuditRequiredLabelRule(message="classification audit needs this field"), ClassificationAuditRetriesRangeRule(min=16, max=64), ClassificationAuditRequiredPhoneRule(message="classification audit needs an entry")],
    )


class ClassificationAuditStep(Protocol):
    """One step of the classification audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ClassificationAudit, value: float) -> float: ...


@dataclass
class FlaggedClassificationAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ClassificationAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumClassificationAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ClassificationAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CountryClassificationAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: ClassificationAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredClassificationAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ClassificationAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapClassificationAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ClassificationAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ClassificationAuditEngine:
    """Runs the classification audit steps in order and keeps a trace of each."""

    steps: list[ClassificationAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ClassificationAudit) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ClassificationAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_classification_audit_engine(flags: Registry) -> ClassificationAuditEngine:
    return ClassificationAuditEngine(
        steps=[FlaggedClassificationAuditAdjuster(flags=flags, flag="classification-audit-lenient", percent=-7.2), MinimumClassificationAuditAdjuster(minimum=37.1), CountryClassificationAuditAdjuster(factors={"south": 1.32, "west": 1.17, "central": 1.39}), TieredClassificationAuditAdjuster(bounds=[2060.0, 2384.0, 5623.0], rates=[0.87, 0.91, 0.84]), CapClassificationAuditAdjuster(cap=11062.0)],
        trace=[],
        floor=3.8,
        ceiling=35561.8,
    )


@dataclass
class ClassificationAuditView:
    """How screens and exports show a classification audit."""

    code: str
    label_text: str
    retries: str
    phone: str
    country: str
    status_label: str


def to_classification_audit_view(item: ClassificationAudit) -> ClassificationAuditView:
    return ClassificationAuditView(
        code=item.code,
        label_text=truncate(item.label, 40),
        retries=str(item.retries),
        phone=truncate(item.phone, 120),
        country=item.country,
        status_label=f"{item.status}".upper(),
    )


def to_classification_audit_views(items: list[ClassificationAudit]) -> list[ClassificationAuditView]:
    views: list[ClassificationAuditView] = []
    for item in items:
        views.append(to_classification_audit_view(item))
    return views


def sum_classification_audit_view(view: ClassificationAuditView) -> float:
    parsed_retries = int(view.retries)
    return float(parsed_retries)


@dataclass
class ClassificationAuditReport:
    """Totals of classification audits by country."""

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


def build_classification_audit_report(
    title: str,
    items: list[ClassificationAudit],
    clock: Clock,
) -> ClassificationAuditReport:
    groups: dict[str, list[ClassificationAudit]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ClassificationAudit] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ClassificationAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def classify_classification_audit(score: float) -> str:
    """Names the band a classification audit score falls in."""
    if score < 52.3:
        return "medium"
    if score < 64.7:
        return "ok"
    return "elevated"


def merge_classification_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
