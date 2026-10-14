"""Lenient consent agreements: the record, its calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class LenientConsentAgreementStatus(StrEnum):
    """Where a lenient consent agreement is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class LenientConsentAgreement:
    """A lenient consent agreement. Its code is unique within a tenant."""

    code: str
    name: str
    minimum: float
    column: str
    category: str
    grace_days: int
    archived: bool
    discount: float
    limit: int
    currency: str
    status: LenientConsentAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientConsentAgreementStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: LenientConsentAgreementStatus) -> bool:
        match self.status:
            case LenientConsentAgreementStatus.REQUESTED:
                match next_:
                    case LenientConsentAgreementStatus.EXPIRED:
                        return True
                return False
            case LenientConsentAgreementStatus.GRANTED:
                match next_:
                    case LenientConsentAgreementStatus.EXPIRED:
                        return True
                return False
            case LenientConsentAgreementStatus.REVOKED:
                return next_ == LenientConsentAgreementStatus.EXPIRED
        return False

    def move_to(self, next_: LenientConsentAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient consent agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def effective_value(self) -> float:
        return round(self.minimum + self.discount, 2)

    def copy(self) -> LenientConsentAgreement:
        return LenientConsentAgreement(
            code=self.code,
            name=self.name,
            minimum=self.minimum,
            column=self.column,
            category=self.category,
            grace_days=self.grace_days,
            archived=self.archived,
            discount=self.discount,
            limit=self.limit,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_lenient_consent_agreement(code: str, name: str) -> LenientConsentAgreement:
    """Starts a lenient consent agreement in status requested."""
    return LenientConsentAgreement(
        code=code,
        name=name,
        minimum=0.0,
        column="",
        category="",
        grace_days=0,
        archived=False,
        discount=0.0,
        limit=0,
        currency="",
        status=LenientConsentAgreementStatus.REQUESTED,
    )


class LenientConsentAgreementAdjuster(Protocol):
    """One step of the lenient consent agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientConsentAgreement, value: float) -> float: ...


@dataclass
class RoundingLenientConsentAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: LenientConsentAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CategoryLenientConsentAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by category"

    def adjust(self, item: LenientConsentAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedLenientConsentAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: LenientConsentAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class MinimumLenientConsentAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientConsentAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LenientConsentAgreementDiscountOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus discount times {self.weight}"

    def adjust(self, item: LenientConsentAgreement, value: float) -> float:
        return value + item.discount * self.weight


@dataclass
class LenientConsentAgreementEngine:
    """Runs the lenient consent agreement steps in order and keeps a trace of each."""

    steps: list[LenientConsentAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: LenientConsentAgreement) -> float:
        current = item.effective_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientConsentAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_lenient_consent_agreement_engine(flags: Registry) -> LenientConsentAgreementEngine:
    return LenientConsentAgreementEngine(
        steps=[RoundingLenientConsentAgreementAdjuster(step=0.1), CategoryLenientConsentAgreementAdjuster(factors={"north": 1.12, "south": 1.16, "retail": 0.96}), FlaggedLenientConsentAgreementAdjuster(flags=flags, flag="lenient-consent-agreement-weighted", percent=-0.7), MinimumLenientConsentAgreementAdjuster(minimum=13.0), LenientConsentAgreementDiscountOffsetAdjuster(weight=1.79)],
        trace=[],
        floor=3.4,
        ceiling=21545.6,
    )


@dataclass
class LenientConsentAgreementView:
    """How screens and exports show a lenient consent agreement."""

    code: str
    name: str
    minimum: str
    column: str
    category: str
    grace_days: str
    archived_text: str
    discount: str
    limit: str
    currency: str
    status_label: str


def to_lenient_consent_agreement_view(item: LenientConsentAgreement) -> LenientConsentAgreementView:
    return LenientConsentAgreementView(
        code=item.code,
        name=item.name,
        minimum=format(item.minimum, ".2f"),
        column=item.column,
        category=truncate(item.category, 120),
        grace_days=str(item.grace_days),
        archived_text=f"{item.archived}",
        discount=format(item.discount, ".2f"),
        limit=str(item.limit),
        currency=item.currency,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_consent_agreement_views(items: list[LenientConsentAgreement]) -> list[LenientConsentAgreementView]:
    views: list[LenientConsentAgreementView] = []
    for item in items:
        views.append(to_lenient_consent_agreement_view(item))
    return views


def sum_lenient_consent_agreement_view(view: LenientConsentAgreementView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_grace_days = int(view.grace_days)
    parsed_discount = float(view.discount)
    return parsed_minimum + float(parsed_grace_days) + parsed_discount


@dataclass
class LenientConsentAgreementReport:
    """Totals of lenient consent agreements by category."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["category", "count", "total", "share"])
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


def build_lenient_consent_agreement_report(
    title: str,
    items: list[LenientConsentAgreement],
    clock: Clock,
) -> LenientConsentAgreementReport:
    groups: dict[str, list[LenientConsentAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LenientConsentAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_value()), 2)
        counts[key] = len(members)
    return LenientConsentAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def lenient_consent_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66857.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66857.0:
            break
        spent += amount
        accepted += 1
    return accepted


def lenient_consent_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def lenient_consent_agreement_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_lenient_consent_agreement(score: float) -> str:
    """Names the band a lenient consent agreement score falls in."""
    if score < 16.3:
        return "low"
    if score < 34.7:
        return "minimal"
    if score < 45.4:
        return "high"
    if score < 65.7:
        return "critical"
    return "ok"
