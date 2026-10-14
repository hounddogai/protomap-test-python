"""Default consent audits: the record, its calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.purpose_draft.global_purpose_batch import classify_global_purpose_batch
from acme_data.domains.governance.purpose.purpose_draft.strict_purpose_draft import StrictPurposeDraft
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultConsentAuditStatus(StrEnum):
    """Where a default consent audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class DefaultConsentAudit:
    """The record of a default consent audit and its current status."""

    code: str
    name: str
    discount: float
    reviewer: str
    drift: float
    attributes: dict[str, str]
    floor_value: float
    window_days: int
    quantity: int
    limit: int
    visible: bool
    status: DefaultConsentAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultConsentAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: DefaultConsentAuditStatus) -> bool:
        match self.status:
            case DefaultConsentAuditStatus.OPEN:
                return next_ == DefaultConsentAuditStatus.RESOLVED
            case DefaultConsentAuditStatus.IN_REVIEW:
                return next_ == DefaultConsentAuditStatus.REOPENED
            case DefaultConsentAuditStatus.RESOLVED:
                match next_:
                    case DefaultConsentAuditStatus.REOPENED | DefaultConsentAuditStatus.ARCHIVED:
                        return True
                return False
            case DefaultConsentAuditStatus.REOPENED:
                return next_ == DefaultConsentAuditStatus.ARCHIVED
        return False

    def move_to(self, next_: DefaultConsentAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default consent audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def effective_exposure(self) -> float:
        return round(self.drift - float(self.quantity), 2)

    def copy(self) -> DefaultConsentAudit:
        return DefaultConsentAudit(
            code=self.code,
            name=self.name,
            discount=self.discount,
            reviewer=self.reviewer,
            drift=self.drift,
            attributes=self.attributes,
            floor_value=self.floor_value,
            window_days=self.window_days,
            quantity=self.quantity,
            limit=self.limit,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_consent_audit(code: str, name: str) -> DefaultConsentAudit:
    """Starts a default consent audit in status open."""
    return DefaultConsentAudit(
        code=code,
        name=name,
        discount=0.0,
        reviewer="",
        drift=0.0,
        attributes={},
        floor_value=0.0,
        window_days=0,
        quantity=0,
        limit=0,
        visible=False,
        status=DefaultConsentAuditStatus.OPEN,
    )


class DefaultConsentAuditStep(Protocol):
    """One step of the default consent audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultConsentAudit, value: float) -> float: ...


@dataclass
class PercentDefaultConsentAuditAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultConsentAudit, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedDefaultConsentAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultConsentAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapDefaultConsentAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultConsentAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredDefaultConsentAuditAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultConsentAudit, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameDefaultConsentAuditAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultConsentAudit, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumDefaultConsentAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: DefaultConsentAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class DefaultConsentAuditEngine:
    """Runs the default consent audit steps in order and keeps a trace of each."""

    steps: list[DefaultConsentAuditStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: DefaultConsentAudit) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[DefaultConsentAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_default_consent_audit_engine(flags: Registry) -> DefaultConsentAuditEngine:
    return DefaultConsentAuditEngine(
        steps=[PercentDefaultConsentAuditAdjuster(percent=19.3), FlaggedDefaultConsentAuditAdjuster(flags=flags, flag="default-consent-audit-weighted", percent=8.4), CapDefaultConsentAuditAdjuster(cap=33762.0), TieredDefaultConsentAuditAdjuster(bounds=[402.0, 3548.0, 9869.0], rates=[0.95, 1.05, 1.12]), NameDefaultConsentAuditAdjuster(factors={"north": 1.06, "retail": 1.15}), MinimumDefaultConsentAuditAdjuster(minimum=5.3)],
        trace=[],
        floor=0.2,
        ceiling=49880.6,
    )


@dataclass
class DefaultConsentAuditReport:
    """Totals of default consent audits by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_default_consent_audit_report(
    title: str,
    items: list[DefaultConsentAudit],
    clock: Clock,
) -> DefaultConsentAuditReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_exposure()
        counts[key] = counts.get(key, 0) + 1
    return DefaultConsentAuditReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_consent_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def default_consent_audit_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def default_consent_audit_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 243.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 243.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_strict_purpose_drafts_for_audit(items: list[StrictPurposeDraft]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_default_consent_audits_from_draft(items: list[StrictPurposeDraft]) -> list[DefaultConsentAudit]:
    out: list[DefaultConsentAudit] = []
    for item in items:
        derived = new_default_consent_audit(item.code + "-copy", item.label())
        out.append(derived)
    return out


def rank_default_consent_audit(item: DefaultConsentAudit) -> str:
    return classify_global_purpose_batch(item.effective_exposure())
