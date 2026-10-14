"""Access request scores: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.manual_audit_manifest.adaptive_audit_preference import (
    adaptive_audit_preference_weight,
)
from acme_data.domains.governance.audit.manual_audit_manifest.batched_audit_agreement import BatchedAuditAgreement
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AccessRequestScoreStatus(StrEnum):
    """Where a access request score is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class AccessRequestScore:
    """A access request score. Its code is unique within a tenant."""

    code: str
    name: str
    updated_at: int
    sample_rate: float
    summary: str
    category: str
    watermark: int
    status: AccessRequestScoreStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AccessRequestScoreStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: AccessRequestScoreStatus) -> bool:
        match self.status:
            case AccessRequestScoreStatus.OPEN:
                return next_ == AccessRequestScoreStatus.RESOLVED or next_ == AccessRequestScoreStatus.REOPENED
            case AccessRequestScoreStatus.IN_REVIEW:
                return next_ == AccessRequestScoreStatus.REOPENED
            case AccessRequestScoreStatus.RESOLVED:
                match next_:
                    case AccessRequestScoreStatus.REOPENED:
                        return True
                return False
            case AccessRequestScoreStatus.REOPENED:
                match next_:
                    case AccessRequestScoreStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: AccessRequestScoreStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"access request score {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def net_total(self) -> float:
        return round(float(self.watermark) * self.sample_rate, 2)

    def copy(self) -> AccessRequestScore:
        return AccessRequestScore(
            code=self.code,
            name=self.name,
            updated_at=self.updated_at,
            sample_rate=self.sample_rate,
            summary=self.summary,
            category=self.category,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.category)


def new_access_request_score(code: str, name: str) -> AccessRequestScore:
    """Starts a access request score in status open."""
    return AccessRequestScore(
        code=code,
        name=name,
        updated_at=0,
        sample_rate=0.0,
        summary="",
        category="",
        watermark=0,
        status=AccessRequestScoreStatus.OPEN,
    )


class AccessRequestScoreRule(Protocol):
    """A rule a access request score must pass. Check returns its problems, or none."""

    def check(self, item: AccessRequestScore) -> list[str]: ...


@dataclass
class AccessRequestScoreRequiredCategoryRule:
    message: str

    def check(self, item: AccessRequestScore) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestScoreRequiredCodeRule:
    message: str

    def check(self, item: AccessRequestScore) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestScoreRequiredNameRule:
    message: str

    def check(self, item: AccessRequestScore) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class AccessRequestScoreSummaryLengthRule:
    max_length: int

    def check(self, item: AccessRequestScore) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestScoreCategoryLengthRule:
    max_length: int

    def check(self, item: AccessRequestScore) -> list[str]:
        size = len(item.category)
        if size > self.max_length:
            return [f"category is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AccessRequestScoreCodePrefixRule:
    prefix: str

    def check(self, item: AccessRequestScore) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AccessRequestScoreValidator:
    """Runs every rule of a access request score."""

    rules: list[AccessRequestScoreRule]

    def validate(self, item: AccessRequestScore) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AccessRequestScore) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AccessRequestScore]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_access_request_score_validator() -> AccessRequestScoreValidator:
    return AccessRequestScoreValidator(
        rules=[AccessRequestScoreRequiredCategoryRule(message="access request score needs an entry"), AccessRequestScoreRequiredCodeRule(message="access request score needs an entry"), AccessRequestScoreRequiredNameRule(message="access request score needs this field"), AccessRequestScoreSummaryLengthRule(max_length=80), AccessRequestScoreCategoryLengthRule(max_length=1000), AccessRequestScoreCodePrefixRule(prefix="ACM")],
    )


class AccessRequestScoreStep(Protocol):
    """One step of the access request score calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AccessRequestScore, value: float) -> float: ...


@dataclass
class MinimumAccessRequestScoreAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AccessRequestScore, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredAccessRequestScoreAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AccessRequestScore, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AccessRequestScoreUpdatedAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus updated at times {self.weight}"

    def adjust(self, item: AccessRequestScore, value: float) -> float:
        return value + float(item.updated_at) * self.weight


@dataclass
class AccessRequestScoreEngine:
    """Runs the access request score steps in order and keeps a trace of each."""

    steps: list[AccessRequestScoreStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: AccessRequestScore) -> float:
        current = item.net_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AccessRequestScore]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_access_request_score_engine() -> AccessRequestScoreEngine:
    return AccessRequestScoreEngine(
        steps=[MinimumAccessRequestScoreAdjuster(minimum=34.1), TieredAccessRequestScoreAdjuster(bounds=[1454.0, 5124.0], rates=[0.94, 1.1]), AccessRequestScoreUpdatedAtOffsetAdjuster(weight=0.16)],
        trace=[],
        floor=3.2,
        ceiling=56974.5,
    )


@dataclass
class AccessRequestScoreView:
    """How screens and exports show a access request score."""

    code_text: str
    name_text: str
    updated_at: str
    sample_rate: str
    summary: str
    category: str
    watermark: str
    status_label: str


def to_access_request_score_view(item: AccessRequestScore) -> AccessRequestScoreView:
    return AccessRequestScoreView(
        code_text=truncate(item.code, 40),
        name_text=truncate(item.name, 64),
        updated_at=str(item.updated_at),
        sample_rate=format(item.sample_rate, ".2f"),
        summary=item.summary,
        category=item.category,
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_access_request_score_views(items: list[AccessRequestScore]) -> list[AccessRequestScoreView]:
    views: list[AccessRequestScoreView] = []
    for item in items:
        views.append(to_access_request_score_view(item))
    return views


def sum_access_request_score_view(view: AccessRequestScoreView) -> float:
    parsed_updated_at = int(view.updated_at)
    parsed_sample_rate = float(view.sample_rate)
    parsed_watermark = int(view.watermark)
    return float(parsed_updated_at) + parsed_sample_rate + float(parsed_watermark)


def probe_access_request_score() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("access-request-score")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def access_request_score_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 68305.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 68305.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_audit_agreements_for_score(items: list[BatchedAuditAgreement]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_access_request_scores_from_agreement(items: list[BatchedAuditAgreement]) -> list[AccessRequestScore]:
    out: list[AccessRequestScore] = []
    for item in items:
        derived = new_access_request_score(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def assign_access_request_score(item: AccessRequestScore) -> float:
    return adaptive_audit_preference_weight(9, True)
