"""Primary consent segments: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.targets.audit_quota import audit_quota_weight
from acme_data.domains.governance.audit.targets.lenient_audit_preference import LenientAuditPreference
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.text import normalize


class PrimaryConsentSegmentStatus(StrEnum):
    """Where a primary consent segment is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class PrimaryConsentSegment:
    """The record of a primary consent segment and its current status."""

    code: str
    title: str
    schema_version: int
    discount: float
    grace_days: int
    contact_email: str
    expires_at: int
    status: PrimaryConsentSegmentStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryConsentSegmentStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: PrimaryConsentSegmentStatus) -> bool:
        match self.status:
            case PrimaryConsentSegmentStatus.DRAFT:
                return next_ == PrimaryConsentSegmentStatus.ACTIVE or next_ == PrimaryConsentSegmentStatus.CLOSED
            case PrimaryConsentSegmentStatus.PENDING:
                return next_ == PrimaryConsentSegmentStatus.SUSPENDED or next_ == PrimaryConsentSegmentStatus.CLOSED
            case PrimaryConsentSegmentStatus.ACTIVE:
                match next_:
                    case PrimaryConsentSegmentStatus.CLOSED:
                        return True
                return False
            case PrimaryConsentSegmentStatus.SUSPENDED:
                return next_ == PrimaryConsentSegmentStatus.CLOSED
        return False

    def move_to(self, next_: PrimaryConsentSegmentStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary consent segment {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def label(self) -> str:
        return f"{'primary consent segment'} {self.code}"

    def net_volume(self) -> float:
        return round(self.discount + float(self.schema_version), 2)

    def copy(self) -> PrimaryConsentSegment:
        return PrimaryConsentSegment(
            code=self.code,
            title=self.title,
            schema_version=self.schema_version,
            discount=self.discount,
            grace_days=self.grace_days,
            contact_email=self.contact_email,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_primary_consent_segment(code: str, title: str) -> PrimaryConsentSegment:
    """Starts a primary consent segment in status draft."""
    return PrimaryConsentSegment(
        code=code,
        title=title,
        schema_version=0,
        discount=0.0,
        grace_days=0,
        contact_email="",
        expires_at=0,
        status=PrimaryConsentSegmentStatus.DRAFT,
    )


class PrimaryConsentSegmentRule(Protocol):
    """A rule a primary consent segment must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryConsentSegment) -> list[str]: ...


@dataclass
class PrimaryConsentSegmentCodeLengthRule:
    max_length: int

    def check(self, item: PrimaryConsentSegment) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryConsentSegmentRequiredTitleRule:
    message: str

    def check(self, item: PrimaryConsentSegment) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryConsentSegmentDiscountRangeRule:
    min: float
    max: float

    def check(self, item: PrimaryConsentSegment) -> list[str]:
        value = item.discount
        if value < self.min or value > self.max:
            return [f"discount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimaryConsentSegmentValidator:
    """Runs every rule of a primary consent segment."""

    rules: list[PrimaryConsentSegmentRule]

    def validate(self, item: PrimaryConsentSegment) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryConsentSegment) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryConsentSegment]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_consent_segment_validator() -> PrimaryConsentSegmentValidator:
    return PrimaryConsentSegmentValidator(
        rules=[PrimaryConsentSegmentCodeLengthRule(max_length=32), PrimaryConsentSegmentRequiredTitleRule(message="primary consent segment needs this field"), PrimaryConsentSegmentDiscountRangeRule(min=9.1, max=3911.3)],
    )


class PrimaryConsentSegmentFactor(Protocol):
    """One step of the primary consent segment calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryConsentSegment, value: float) -> float: ...


@dataclass
class RoundingPrimaryConsentSegmentAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryConsentSegment, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TitlePrimaryConsentSegmentAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: PrimaryConsentSegment, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedPrimaryConsentSegmentAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryConsentSegment, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapPrimaryConsentSegmentAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PrimaryConsentSegment, value: float) -> float:
        return min(value, self.cap)


@dataclass
class MinimumPrimaryConsentSegmentAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryConsentSegment, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PrimaryConsentSegmentEngine:
    """Runs the primary consent segment steps in order and keeps a trace of each."""

    steps: list[PrimaryConsentSegmentFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: PrimaryConsentSegment) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryConsentSegment]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_primary_consent_segment_engine(flags: Registry) -> PrimaryConsentSegmentEngine:
    return PrimaryConsentSegmentEngine(
        steps=[RoundingPrimaryConsentSegmentAdjuster(step=0.1), TitlePrimaryConsentSegmentAdjuster(factors={"retail": 1.0, "west": 0.75}), FlaggedPrimaryConsentSegmentAdjuster(flags=flags, flag="primary-consent-segment-adaptive", percent=8.3), CapPrimaryConsentSegmentAdjuster(cap=17204.0), MinimumPrimaryConsentSegmentAdjuster(minimum=23.2)],
        trace=[],
        floor=4.0,
        ceiling=40645.2,
    )


@dataclass
class PrimaryConsentSegmentView:
    """How screens and exports show a primary consent segment."""

    code_text: str
    title: str
    schema_version: str
    discount: str
    grace_days: str
    contact_email_text: str
    expires_at: str
    status_label: str


def to_primary_consent_segment_view(item: PrimaryConsentSegment) -> PrimaryConsentSegmentView:
    return PrimaryConsentSegmentView(
        code_text=item.code,
        title=item.title,
        schema_version=str(item.schema_version),
        discount=format(item.discount, ".2f"),
        grace_days=str(item.grace_days),
        contact_email_text=item.contact_email,
        expires_at=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_primary_consent_segment_views(items: list[PrimaryConsentSegment]) -> list[PrimaryConsentSegmentView]:
    views: list[PrimaryConsentSegmentView] = []
    for item in items:
        views.append(to_primary_consent_segment_view(item))
    return views


def sum_primary_consent_segment_view(view: PrimaryConsentSegmentView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_discount = float(view.discount)
    parsed_grace_days = int(view.grace_days)
    return float(parsed_schema_version) + parsed_discount + float(parsed_grace_days)


def merge_primary_consent_segment_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def primary_consent_segment_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 7606.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 7606.0:
            break
        spent += amount
        accepted += 1
    return accepted


def primary_consent_segment_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def summarize_lenient_audit_preferences_for_segment(items: list[LenientAuditPreference]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_exposure()
    return totals


def derive_primary_consent_segments_from_preference(
    items: list[LenientAuditPreference],
) -> list[PrimaryConsentSegment]:
    out: list[PrimaryConsentSegment] = []
    for item in items:
        derived = new_primary_consent_segment(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def balance_primary_consent_segment(item: PrimaryConsentSegment) -> float:
    return audit_quota_weight(2, True)
