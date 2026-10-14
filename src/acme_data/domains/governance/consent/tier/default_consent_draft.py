"""Default consent drafts: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.access_request.request_agreement.adaptive_access_request_agreement import (
    AdaptiveAccessRequestAgreement,
)
from acme_data.domains.governance.access_request.request_agreement.rolling_access_request_target import (
    classify_rolling_access_request_target,
)
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class DefaultConsentDraftStatus(StrEnum):
    """Where a default consent draft is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class DefaultConsentDraft:
    """One default consent draft, with what the planners need to act on it."""

    code: str
    label: str
    archived: bool
    summary: str
    batch_size: int
    country: str
    ends_at: int
    bytes_scanned: int
    discount: float
    updated_at: int
    status: DefaultConsentDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultConsentDraftStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: DefaultConsentDraftStatus) -> bool:
        match self.status:
            case DefaultConsentDraftStatus.REQUESTED:
                match next_:
                    case DefaultConsentDraftStatus.REVOKED | DefaultConsentDraftStatus.EXPIRED:
                        return True
                return False
            case DefaultConsentDraftStatus.GRANTED:
                match next_:
                    case DefaultConsentDraftStatus.REVOKED | DefaultConsentDraftStatus.EXPIRED:
                        return True
                return False
            case DefaultConsentDraftStatus.REVOKED:
                match next_:
                    case DefaultConsentDraftStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: DefaultConsentDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default consent draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def net_total(self) -> float:
        return round(float(self.ends_at) + self.discount, 2)

    def copy(self) -> DefaultConsentDraft:
        return DefaultConsentDraft(
            code=self.code,
            label=self.label,
            archived=self.archived,
            summary=self.summary,
            batch_size=self.batch_size,
            country=self.country,
            ends_at=self.ends_at,
            bytes_scanned=self.bytes_scanned,
            discount=self.discount,
            updated_at=self.updated_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_default_consent_draft(code: str, label: str) -> DefaultConsentDraft:
    """Starts a default consent draft in status requested."""
    return DefaultConsentDraft(
        code=code,
        label=label,
        archived=False,
        summary="",
        batch_size=0,
        country="",
        ends_at=0,
        bytes_scanned=0,
        discount=0.0,
        updated_at=0,
        status=DefaultConsentDraftStatus.REQUESTED,
    )


class DefaultConsentDraftRule(Protocol):
    """A rule a default consent draft must pass. Check returns its problems, or none."""

    def check(self, item: DefaultConsentDraft) -> list[str]: ...


@dataclass
class DefaultConsentDraftBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: DefaultConsentDraft) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class DefaultConsentDraftBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: DefaultConsentDraft) -> list[str]:
        value = item.bytes_scanned
        if value < self.min or value > self.max:
            return [f"bytes scanned {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class DefaultConsentDraftRequiredCountryRule:
    message: str

    def check(self, item: DefaultConsentDraft) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultConsentDraftArchivedGuardRule:
    limit: int

    def check(self, item: DefaultConsentDraft) -> list[str]:
        if item.archived and item.batch_size > self.limit:
            return [f"batch size {item.batch_size} exceeds {self.limit} while archived"]
        return []


@dataclass
class DefaultConsentDraftRequiredCodeRule:
    message: str

    def check(self, item: DefaultConsentDraft) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultConsentDraftSummaryLengthRule:
    max_length: int

    def check(self, item: DefaultConsentDraft) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultConsentDraftValidator:
    """Runs every rule of a default consent draft."""

    rules: list[DefaultConsentDraftRule]

    def validate(self, item: DefaultConsentDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultConsentDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultConsentDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_consent_draft_validator() -> DefaultConsentDraftValidator:
    return DefaultConsentDraftValidator(
        rules=[DefaultConsentDraftBatchSizeRangeRule(min=16, max=80), DefaultConsentDraftBytesScannedRangeRule(min=32, max=32), DefaultConsentDraftRequiredCountryRule(message="default consent draft needs a value"), DefaultConsentDraftArchivedGuardRule(limit=86400), DefaultConsentDraftRequiredCodeRule(message="default consent draft needs a value"), DefaultConsentDraftSummaryLengthRule(max_length=120)],
    )


class DefaultConsentDraftAdjuster(Protocol):
    """One step of the default consent draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultConsentDraft, value: float) -> float: ...


@dataclass
class TieredDefaultConsentDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultConsentDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingDefaultConsentDraftAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultConsentDraft, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapDefaultConsentDraftAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultConsentDraft, value: float) -> float:
        return min(value, self.cap)


@dataclass
class DefaultConsentDraftEngine:
    """Runs the default consent draft steps in order and keeps a trace of each."""

    steps: list[DefaultConsentDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultConsentDraft) -> float:
        current = item.net_total()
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

    def evaluate_all(self, items: list[DefaultConsentDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_consent_draft_engine() -> DefaultConsentDraftEngine:
    return DefaultConsentDraftEngine(
        steps=[TieredDefaultConsentDraftAdjuster(bounds=[5480.0, 8036.0, 8956.0], rates=[0.96, 1.07, 0.83]), RoundingDefaultConsentDraftAdjuster(step=0.1), CapDefaultConsentDraftAdjuster(cap=27211.0)],
        trace=[],
        floor=2.1,
        ceiling=73429.5,
    )


@dataclass
class DefaultConsentDraftView:
    """How screens and exports show a default consent draft."""

    code: str
    label: str
    archived: str
    summary_text: str
    batch_size_text: str
    country_text: str
    ends_at: str
    bytes_scanned: str
    discount: str
    updated_at_text: str
    status_label: str


def to_default_consent_draft_view(item: DefaultConsentDraft) -> DefaultConsentDraftView:
    return DefaultConsentDraftView(
        code=item.code,
        label=item.label,
        archived=f"{item.archived}",
        summary_text=item.summary,
        batch_size_text=str(item.batch_size),
        country_text=truncate(item.country, 64),
        ends_at=str(item.ends_at),
        bytes_scanned=str(item.bytes_scanned),
        discount=format(item.discount, ".2f"),
        updated_at_text=str(item.updated_at),
        status_label=f"{item.status}".upper(),
    )


def to_default_consent_draft_views(items: list[DefaultConsentDraft]) -> list[DefaultConsentDraftView]:
    views: list[DefaultConsentDraftView] = []
    for item in items:
        views.append(to_default_consent_draft_view(item))
    return views


def sum_default_consent_draft_view(view: DefaultConsentDraftView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_ends_at = int(view.ends_at)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_batch_size) + float(parsed_ends_at) + float(parsed_bytes_scanned)


def default_consent_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 54497.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 54497.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_default_consent_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-consent-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_adaptive_access_request_agreements_for_draft(
    items: list[AdaptiveAccessRequestAgreement],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_default_consent_drafts_from_agreement(
    items: list[AdaptiveAccessRequestAgreement],
) -> list[DefaultConsentDraft]:
    out: list[DefaultConsentDraft] = []
    for item in items:
        derived = new_default_consent_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def plan_default_consent_draft(item: DefaultConsentDraft) -> str:
    return classify_rolling_access_request_target(item.net_total())
