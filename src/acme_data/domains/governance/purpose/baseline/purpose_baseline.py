"""Purpose baselines: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.group.adaptive_consent_group import adaptive_consent_group_weight
from acme_data.domains.governance.consent.group.rolling_consent_claim import RollingConsentClaim
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class PurposeBaselineStatus(StrEnum):
    """Where a purpose baseline is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PurposeBaseline:
    """The record of a purpose baseline and its current status."""

    code: str
    name: str
    tags: list[str]
    amount: float
    attempts: int
    row_count: int
    ends_at: int
    status: PurposeBaselineStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PurposeBaselineStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PurposeBaselineStatus) -> bool:
        match self.status:
            case PurposeBaselineStatus.OPEN:
                match next_:
                    case PurposeBaselineStatus.IN_REVIEW:
                        return True
                return False
            case PurposeBaselineStatus.IN_REVIEW:
                return next_ == PurposeBaselineStatus.RESOLVED
            case PurposeBaselineStatus.RESOLVED:
                match next_:
                    case PurposeBaselineStatus.REOPENED | PurposeBaselineStatus.ARCHIVED:
                        return True
                return False
            case PurposeBaselineStatus.REOPENED:
                return next_ == PurposeBaselineStatus.ARCHIVED
        return False

    def move_to(self, next_: PurposeBaselineStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"purpose baseline {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_volume(self) -> float:
        return round(float(self.ends_at) - self.amount, 2)

    def copy(self) -> PurposeBaseline:
        return PurposeBaseline(
            code=self.code,
            name=self.name,
            tags=self.tags,
            amount=self.amount,
            attempts=self.attempts,
            row_count=self.row_count,
            ends_at=self.ends_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_purpose_baseline(code: str, name: str) -> PurposeBaseline:
    """Starts a purpose baseline in status open."""
    return PurposeBaseline(
        code=code,
        name=name,
        tags=[],
        amount=0.0,
        attempts=0,
        row_count=0,
        ends_at=0,
        status=PurposeBaselineStatus.OPEN,
    )


class PurposeBaselineRule(Protocol):
    """A rule a purpose baseline must pass. Check returns its problems, or none."""

    def check(self, item: PurposeBaseline) -> list[str]: ...


@dataclass
class PurposeBaselineTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: PurposeBaseline) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class PurposeBaselineCodeLengthRule:
    max_length: int

    def check(self, item: PurposeBaseline) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeBaselineAmountRangeRule:
    min: float
    max: float

    def check(self, item: PurposeBaseline) -> list[str]:
        value = item.amount
        if value < self.min or value > self.max:
            return [f"amount {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PurposeBaselineAllowedNameRule:
    allowed: list[str]

    def check(self, item: PurposeBaseline) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is too long"]
        return []


@dataclass
class PurposeBaselineNameLengthRule:
    max_length: int

    def check(self, item: PurposeBaseline) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PurposeBaselineValidator:
    """Runs every rule of a purpose baseline."""

    rules: list[PurposeBaselineRule]

    def validate(self, item: PurposeBaseline) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PurposeBaseline) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PurposeBaseline]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_purpose_baseline_validator() -> PurposeBaselineValidator:
    return PurposeBaselineValidator(
        rules=[PurposeBaselineTagsLimitRule(max_count=255, banned=["fallback", "scheduled", "strict"]), PurposeBaselineCodeLengthRule(max_length=80), PurposeBaselineAmountRangeRule(min=8.0, max=75.9), PurposeBaselineAllowedNameRule(allowed=["scheduled", "tiered"]), PurposeBaselineNameLengthRule(max_length=64)],
    )


class PurposeBaselineFactor(Protocol):
    """One step of the purpose baseline calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PurposeBaseline, value: float) -> float: ...


@dataclass
class FlaggedPurposeBaselineAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PurposeBaseline, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPurposeBaselineAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PurposeBaseline, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NamePurposeBaselineAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: PurposeBaseline, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapPurposeBaselineAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PurposeBaseline, value: float) -> float:
        return min(value, self.cap)


@dataclass
class PercentPurposeBaselineAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PurposeBaseline, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PurposeBaselineEngine:
    """Runs the purpose baseline steps in order and keeps a trace of each."""

    steps: list[PurposeBaselineFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: PurposeBaseline) -> float:
        current = item.effective_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PurposeBaseline]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_purpose_baseline_engine(flags: Registry) -> PurposeBaselineEngine:
    return PurposeBaselineEngine(
        steps=[FlaggedPurposeBaselineAdjuster(flags=flags, flag="purpose-baseline-seasonal", percent=5.1), TieredPurposeBaselineAdjuster(bounds=[4615.0, 6650.0], rates=[1.08, 0.99]), NamePurposeBaselineAdjuster(factors={"south": 1.21}), CapPurposeBaselineAdjuster(cap=21879.0), PercentPurposeBaselineAdjuster(percent=6.0)],
        trace=[],
        floor=1.4,
        ceiling=35558.7,
    )


@dataclass
class PurposeBaselineView:
    """How screens and exports show a purpose baseline."""

    code: str
    name: str
    amount: str
    attempts: str
    row_count: str
    ends_at_text: str
    status_label: str


def to_purpose_baseline_view(item: PurposeBaseline) -> PurposeBaselineView:
    return PurposeBaselineView(
        code=item.code,
        name=item.name,
        amount=format(item.amount, ".2f"),
        attempts=str(item.attempts),
        row_count=str(item.row_count),
        ends_at_text=str(item.ends_at),
        status_label=f"{item.status}".upper(),
    )


def to_purpose_baseline_views(items: list[PurposeBaseline]) -> list[PurposeBaselineView]:
    views: list[PurposeBaselineView] = []
    for item in items:
        views.append(to_purpose_baseline_view(item))
    return views


def sum_purpose_baseline_view(view: PurposeBaselineView) -> float:
    parsed_amount = float(view.amount)
    parsed_attempts = int(view.attempts)
    parsed_row_count = int(view.row_count)
    return parsed_amount + float(parsed_attempts) + float(parsed_row_count)


def purpose_baseline_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def probe_purpose_baseline() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("purpose-baseline")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def purpose_baseline_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.97
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def purpose_baseline_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 78348.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 78348.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_rolling_consent_claims_for_baseline(items: list[RollingConsentClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_value()
    return totals


def derive_purpose_baselines_from_claim(items: list[RollingConsentClaim]) -> list[PurposeBaseline]:
    out: list[PurposeBaseline] = []
    for item in items:
        derived = new_purpose_baseline(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_purpose_baseline(item: PurposeBaseline) -> float:
    return adaptive_consent_group_weight(7, True)
