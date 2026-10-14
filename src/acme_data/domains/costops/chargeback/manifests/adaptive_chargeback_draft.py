"""Adaptive chargeback drafts: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.idle_cluster.request.primary_idle_cluster_request import (
    PrimaryIdleClusterRequest,
    primary_idle_cluster_request_bucket,
)
from acme_data.kit.numbers import clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class AdaptiveChargebackDraftStatus(StrEnum):
    """Where a adaptive chargeback draft is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class AdaptiveChargebackDraft:
    """A adaptive chargeback draft as the chargeback team keeps it."""

    code: str
    label: str
    rate: float
    expires_at: int
    starts_at: int
    minimum: float
    country: str
    quantity: int
    notes: str
    region: str
    status: AdaptiveChargebackDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AdaptiveChargebackDraftStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: AdaptiveChargebackDraftStatus) -> bool:
        match self.status:
            case AdaptiveChargebackDraftStatus.CREATED:
                match next_:
                    case AdaptiveChargebackDraftStatus.PUBLISHED:
                        return True
                return False
            case AdaptiveChargebackDraftStatus.VALIDATED:
                match next_:
                    case AdaptiveChargebackDraftStatus.PUBLISHED:
                        return True
                return False
            case AdaptiveChargebackDraftStatus.PUBLISHED:
                match next_:
                    case AdaptiveChargebackDraftStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: AdaptiveChargebackDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"adaptive chargeback draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_volume(self) -> float:
        return round(float(self.starts_at) + float(self.quantity), 2)

    def copy(self) -> AdaptiveChargebackDraft:
        return AdaptiveChargebackDraft(
            code=self.code,
            label=self.label,
            rate=self.rate,
            expires_at=self.expires_at,
            starts_at=self.starts_at,
            minimum=self.minimum,
            country=self.country,
            quantity=self.quantity,
            notes=self.notes,
            region=self.region,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_adaptive_chargeback_draft(code: str, label: str) -> AdaptiveChargebackDraft:
    """Starts a adaptive chargeback draft in status created."""
    return AdaptiveChargebackDraft(
        code=code,
        label=label,
        rate=0.0,
        expires_at=0,
        starts_at=0,
        minimum=0.0,
        country="",
        quantity=0,
        notes="",
        region="",
        status=AdaptiveChargebackDraftStatus.CREATED,
    )


class AdaptiveChargebackDraftRule(Protocol):
    """A rule a adaptive chargeback draft must pass. Check returns its problems, or none."""

    def check(self, item: AdaptiveChargebackDraft) -> list[str]: ...


@dataclass
class AdaptiveChargebackDraftAllowedCodeRule:
    allowed: list[str]

    def check(self, item: AdaptiveChargebackDraft) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is blocked"]
        return []


@dataclass
class AdaptiveChargebackDraftCodeLengthRule:
    max_length: int

    def check(self, item: AdaptiveChargebackDraft) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveChargebackDraftNotesLengthRule:
    max_length: int

    def check(self, item: AdaptiveChargebackDraft) -> list[str]:
        size = len(item.notes)
        if size > self.max_length:
            return [f"notes is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AdaptiveChargebackDraftRequiredCountryRule:
    message: str

    def check(self, item: AdaptiveChargebackDraft) -> list[str]:
        if item.country.strip() == "":
            return [self.message]
        return []


@dataclass
class AdaptiveChargebackDraftRateRangeRule:
    min: float
    max: float

    def check(self, item: AdaptiveChargebackDraft) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveChargebackDraftExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: AdaptiveChargebackDraft) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AdaptiveChargebackDraftValidator:
    """Runs every rule of a adaptive chargeback draft."""

    rules: list[AdaptiveChargebackDraftRule]

    def validate(self, item: AdaptiveChargebackDraft) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: AdaptiveChargebackDraft) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AdaptiveChargebackDraft]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_adaptive_chargeback_draft_validator() -> AdaptiveChargebackDraftValidator:
    return AdaptiveChargebackDraftValidator(
        rules=[AdaptiveChargebackDraftAllowedCodeRule(allowed=["strict"]), AdaptiveChargebackDraftCodeLengthRule(max_length=64), AdaptiveChargebackDraftNotesLengthRule(max_length=32), AdaptiveChargebackDraftRequiredCountryRule(message="adaptive chargeback draft needs this field"), AdaptiveChargebackDraftRateRangeRule(min=7.6, max=3739.5), AdaptiveChargebackDraftExpiresAtRangeRule(min=3600, max=86400)],
    )


class AdaptiveChargebackDraftAdjuster(Protocol):
    """One step of the adaptive chargeback draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AdaptiveChargebackDraft, value: float) -> float: ...


@dataclass
class TieredAdaptiveChargebackDraftAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AdaptiveChargebackDraft, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class AdaptiveChargebackDraftStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: AdaptiveChargebackDraft, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class MinimumAdaptiveChargebackDraftAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: AdaptiveChargebackDraft, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class AdaptiveChargebackDraftEngine:
    """Runs the adaptive chargeback draft steps in order and keeps a trace of each."""

    steps: list[AdaptiveChargebackDraftAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AdaptiveChargebackDraft) -> float:
        current = item.net_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AdaptiveChargebackDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_adaptive_chargeback_draft_engine() -> AdaptiveChargebackDraftEngine:
    return AdaptiveChargebackDraftEngine(
        steps=[TieredAdaptiveChargebackDraftAdjuster(bounds=[999.0, 2029.0, 4038.0], rates=[1.12, 1.15, 0.8]), AdaptiveChargebackDraftStartsAtOffsetAdjuster(weight=1.99), MinimumAdaptiveChargebackDraftAdjuster(minimum=40.4)],
        trace=[],
        floor=0.8,
        ceiling=23782.2,
    )


@dataclass
class AdaptiveChargebackDraftView:
    """How screens and exports show a adaptive chargeback draft."""

    code: str
    label: str
    rate: str
    expires_at: str
    starts_at: str
    minimum: str
    country: str
    quantity_text: str
    notes: str
    region_text: str
    status_label: str


def to_adaptive_chargeback_draft_view(item: AdaptiveChargebackDraft) -> AdaptiveChargebackDraftView:
    return AdaptiveChargebackDraftView(
        code=item.code,
        label=truncate(item.label, 120),
        rate=format(item.rate, ".2f"),
        expires_at=str(item.expires_at),
        starts_at=str(item.starts_at),
        minimum=format(item.minimum, ".2f"),
        country=item.country,
        quantity_text=str(item.quantity),
        notes=item.notes,
        region_text=item.region,
        status_label=f"{item.status}".upper(),
    )


def to_adaptive_chargeback_draft_views(items: list[AdaptiveChargebackDraft]) -> list[AdaptiveChargebackDraftView]:
    views: list[AdaptiveChargebackDraftView] = []
    for item in items:
        views.append(to_adaptive_chargeback_draft_view(item))
    return views


def sum_adaptive_chargeback_draft_view(view: AdaptiveChargebackDraftView) -> float:
    parsed_rate = float(view.rate)
    parsed_expires_at = int(view.expires_at)
    parsed_starts_at = int(view.starts_at)
    return parsed_rate + float(parsed_expires_at) + float(parsed_starts_at)


def probe_adaptive_chargeback_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("adaptive-chargeback-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_adaptive_chargeback_draft(score: float) -> str:
    """Names the band a adaptive chargeback draft score falls in."""
    if score < 1.8:
        return "minimal"
    if score < 22.3:
        return "elevated"
    if score < 46.4:
        return "critical"
    return "low"


def summarize_primary_idle_cluster_requests_for_draft(items: list[PrimaryIdleClusterRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_load()
    return totals


def derive_adaptive_chargeback_drafts_from_request(
    items: list[PrimaryIdleClusterRequest],
) -> list[AdaptiveChargebackDraft]:
    out: list[AdaptiveChargebackDraft] = []
    for item in items:
        derived = new_adaptive_chargeback_draft(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def estimate_adaptive_chargeback_draft(item: AdaptiveChargebackDraft) -> str:
    return primary_idle_cluster_request_bucket(item.net_volume())
