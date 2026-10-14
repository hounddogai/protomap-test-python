"""Default snapshot reviews: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.parameter.parameter_record.manual_parameter_record import (
    classify_manual_parameter_record,
)
from acme_data.domains.notebooks.parameter.parameter_record.regional_parameter_digest import RegionalParameterDigest
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class DefaultSnapshotReviewStatus(StrEnum):
    """Where a default snapshot review is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultSnapshotReview:
    """One default snapshot review, with what the planners need to act on it."""

    code: str
    name: str
    batch_size: int
    ceiling: float
    job_id: str
    locale: str
    status: DefaultSnapshotReviewStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultSnapshotReviewStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultSnapshotReviewStatus) -> bool:
        match self.status:
            case DefaultSnapshotReviewStatus.REQUESTED:
                match next_:
                    case DefaultSnapshotReviewStatus.GRANTED | DefaultSnapshotReviewStatus.EXPIRED:
                        return True
                return False
            case DefaultSnapshotReviewStatus.GRANTED:
                return next_ == DefaultSnapshotReviewStatus.EXPIRED
            case DefaultSnapshotReviewStatus.REVOKED:
                return next_ == DefaultSnapshotReviewStatus.EXPIRED
        return False

    def move_to(self, next_: DefaultSnapshotReviewStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default snapshot review {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_load(self) -> float:
        return round(float(self.batch_size) + self.ceiling, 2)

    def copy(self) -> DefaultSnapshotReview:
        return DefaultSnapshotReview(
            code=self.code,
            name=self.name,
            batch_size=self.batch_size,
            ceiling=self.ceiling,
            job_id=self.job_id,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_default_snapshot_review(code: str, name: str) -> DefaultSnapshotReview:
    """Starts a default snapshot review in status requested."""
    return DefaultSnapshotReview(
        code=code,
        name=name,
        batch_size=0,
        ceiling=0.0,
        job_id="",
        locale="",
        status=DefaultSnapshotReviewStatus.REQUESTED,
    )


class DefaultSnapshotReviewRule(Protocol):
    """A rule a default snapshot review must pass. Check returns its problems, or none."""

    def check(self, item: DefaultSnapshotReview) -> list[str]: ...


@dataclass
class DefaultSnapshotReviewNameLengthRule:
    max_length: int

    def check(self, item: DefaultSnapshotReview) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSnapshotReviewJobIdLengthRule:
    max_length: int

    def check(self, item: DefaultSnapshotReview) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSnapshotReviewRequiredLocaleRule:
    message: str

    def check(self, item: DefaultSnapshotReview) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultSnapshotReviewCeilingRangeRule:
    min: float
    max: float

    def check(self, item: DefaultSnapshotReview) -> list[str]:
        value = item.ceiling
        if value < self.min or value > self.max:
            return [f"ceiling {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultSnapshotReviewCodeLengthRule:
    max_length: int

    def check(self, item: DefaultSnapshotReview) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultSnapshotReviewValidator:
    """Runs every rule of a default snapshot review."""

    rules: list[DefaultSnapshotReviewRule]

    def validate(self, item: DefaultSnapshotReview) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: DefaultSnapshotReview) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultSnapshotReview]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_snapshot_review_validator() -> DefaultSnapshotReviewValidator:
    return DefaultSnapshotReviewValidator(
        rules=[DefaultSnapshotReviewNameLengthRule(max_length=3600), DefaultSnapshotReviewJobIdLengthRule(max_length=255), DefaultSnapshotReviewRequiredLocaleRule(message="default snapshot review needs an entry"), DefaultSnapshotReviewCeilingRangeRule(min=0.9, max=616.0), DefaultSnapshotReviewCodeLengthRule(max_length=16)],
    )


class DefaultSnapshotReviewFactor(Protocol):
    """One step of the default snapshot review calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultSnapshotReview, value: float) -> float: ...


@dataclass
class RoundingDefaultSnapshotReviewAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultSnapshotReview, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LocaleDefaultSnapshotReviewAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by locale"

    def adjust(self, item: DefaultSnapshotReview, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapDefaultSnapshotReviewAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultSnapshotReview, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentDefaultSnapshotReviewAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultSnapshotReview, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultSnapshotReviewEngine:
    """Runs the default snapshot review steps in order and keeps a trace of each."""

    steps: list[DefaultSnapshotReviewFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: DefaultSnapshotReview) -> float:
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

    def evaluate_all(self, items: list[DefaultSnapshotReview]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_default_snapshot_review_engine() -> DefaultSnapshotReviewEngine:
    return DefaultSnapshotReviewEngine(
        steps=[RoundingDefaultSnapshotReviewAdjuster(step=0.5), LocaleDefaultSnapshotReviewAdjuster(factors={"central": 0.8, "online": 0.94, "west": 1.13}), CapDefaultSnapshotReviewAdjuster(cap=40188.0), PercentDefaultSnapshotReviewAdjuster(percent=15.9)],
        trace=[],
        floor=1.0,
        ceiling=56813.6,
    )


@dataclass
class DefaultSnapshotReviewView:
    """How screens and exports show a default snapshot review."""

    code: str
    name_text: str
    batch_size_text: str
    ceiling_text: str
    job_id: str
    locale: str
    status_label: str


def to_default_snapshot_review_view(item: DefaultSnapshotReview) -> DefaultSnapshotReviewView:
    return DefaultSnapshotReviewView(
        code=truncate(item.code, 120),
        name_text=item.name,
        batch_size_text=str(item.batch_size),
        ceiling_text=format(item.ceiling, ".2f"),
        job_id=item.job_id,
        locale=item.locale,
        status_label=f"{item.status}".upper(),
    )


def to_default_snapshot_review_views(items: list[DefaultSnapshotReview]) -> list[DefaultSnapshotReviewView]:
    views: list[DefaultSnapshotReviewView] = []
    for item in items:
        views.append(to_default_snapshot_review_view(item))
    return views


def sum_default_snapshot_review_view(view: DefaultSnapshotReviewView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_ceiling = float(view.ceiling_text)
    return float(parsed_batch_size) + parsed_ceiling


@dataclass
class DefaultSnapshotReviewReport:
    """Totals of default snapshot reviews by locale."""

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


def build_default_snapshot_review_report(
    title: str,
    items: list[DefaultSnapshotReview],
    clock: Clock,
) -> DefaultSnapshotReviewReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_load()
        counts[key] = counts.get(key, 0) + 1
    return DefaultSnapshotReviewReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_snapshot_review_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 24236.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 24236.0:
            break
        spent += amount
        accepted += 1
    return accepted


def default_snapshot_review_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 300:
        return 0
    return span // 86400


def default_snapshot_review_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def summarize_regional_parameter_digests_for_review(items: list[RegionalParameterDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_default_snapshot_reviews_from_digest(
    items: list[RegionalParameterDigest],
) -> list[DefaultSnapshotReview]:
    out: list[DefaultSnapshotReview] = []
    for item in items:
        derived = new_default_snapshot_review(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_default_snapshot_review(item: DefaultSnapshotReview) -> str:
    return classify_manual_parameter_record(item.effective_load())
