"""Cache entry agreements: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.plan_score.pending_query_plan_audit import PendingQueryPlanAudit
from acme_data.domains.semantic.query_plan.plan_score.primary_query_plan_request import (
    primary_query_plan_request_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class CacheEntryAgreementStatus(StrEnum):
    """Where a cache entry agreement is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class CacheEntryAgreement:
    """A cache entry agreement. Its code is unique within a tenant."""

    code: str
    label: str
    budget: float
    phone: str
    sample_rate: float
    batch_size: int
    grace_days: int
    bytes_scanned: int
    segment: str
    summary: str
    status: CacheEntryAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CacheEntryAgreementStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: CacheEntryAgreementStatus) -> bool:
        match self.status:
            case CacheEntryAgreementStatus.DRAFT:
                return next_ == CacheEntryAgreementStatus.CLOSED
            case CacheEntryAgreementStatus.PENDING:
                return next_ == CacheEntryAgreementStatus.SUSPENDED or next_ == CacheEntryAgreementStatus.CLOSED
            case CacheEntryAgreementStatus.ACTIVE:
                return next_ == CacheEntryAgreementStatus.SUSPENDED
            case CacheEntryAgreementStatus.SUSPENDED:
                return next_ == CacheEntryAgreementStatus.CLOSED
        return False

    def move_to(self, next_: CacheEntryAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"cache entry agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def projected_total(self) -> float:
        return round(float(self.grace_days) * self.sample_rate, 2)

    def copy(self) -> CacheEntryAgreement:
        return CacheEntryAgreement(
            code=self.code,
            label=self.label,
            budget=self.budget,
            phone=self.phone,
            sample_rate=self.sample_rate,
            batch_size=self.batch_size,
            grace_days=self.grace_days,
            bytes_scanned=self.bytes_scanned,
            segment=self.segment,
            summary=self.summary,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_cache_entry_agreement(code: str, label: str) -> CacheEntryAgreement:
    """Starts a cache entry agreement in status draft."""
    return CacheEntryAgreement(
        code=code,
        label=label,
        budget=0.0,
        phone="",
        sample_rate=0.0,
        batch_size=0,
        grace_days=0,
        bytes_scanned=0,
        segment="",
        summary="",
        status=CacheEntryAgreementStatus.DRAFT,
    )


class CacheEntryAgreementRule(Protocol):
    """A rule a cache entry agreement must pass. Check returns its problems, or none."""

    def check(self, item: CacheEntryAgreement) -> list[str]: ...


@dataclass
class CacheEntryAgreementBatchSizeRangeRule:
    min: int
    max: int

    def check(self, item: CacheEntryAgreement) -> list[str]:
        value = item.batch_size
        problems: list[str] = []
        if value < self.min:
            problems.append(f"batch size {value} is below {self.min}")
        if value > self.max:
            problems.append(f"batch size {value} is above {self.max}")
        return problems


@dataclass
class CacheEntryAgreementPhoneLengthRule:
    max_length: int

    def check(self, item: CacheEntryAgreement) -> list[str]:
        size = len(item.phone)
        if size > self.max_length:
            return [f"phone is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryAgreementCodeLengthRule:
    max_length: int

    def check(self, item: CacheEntryAgreement) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CacheEntryAgreementRequiredPhoneRule:
    message: str

    def check(self, item: CacheEntryAgreement) -> list[str]:
        if item.phone.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryAgreementRequiredSegmentRule:
    message: str

    def check(self, item: CacheEntryAgreement) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class CacheEntryAgreementValidator:
    """Runs every rule of a cache entry agreement."""

    rules: list[CacheEntryAgreementRule]

    def validate(self, item: CacheEntryAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CacheEntryAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CacheEntryAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_cache_entry_agreement_validator() -> CacheEntryAgreementValidator:
    return CacheEntryAgreementValidator(
        rules=[CacheEntryAgreementBatchSizeRangeRule(min=16, max=3600), CacheEntryAgreementPhoneLengthRule(max_length=80), CacheEntryAgreementCodeLengthRule(max_length=32), CacheEntryAgreementRequiredPhoneRule(message="cache entry agreement needs an entry"), CacheEntryAgreementRequiredSegmentRule(message="cache entry agreement needs this field")],
    )


class CacheEntryAgreementFactor(Protocol):
    """One step of the cache entry agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CacheEntryAgreement, value: float) -> float: ...


@dataclass
class RoundingCacheEntryAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CacheEntryAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PercentCacheEntryAgreementAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: CacheEntryAgreement, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CacheEntryAgreementBatchSizeOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus batch size times {self.weight}"

    def adjust(self, item: CacheEntryAgreement, value: float) -> float:
        return value + float(item.batch_size) * self.weight


@dataclass
class MinimumCacheEntryAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CacheEntryAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CacheEntryAgreementEngine:
    """Runs the cache entry agreement steps in order and keeps a trace of each."""

    steps: list[CacheEntryAgreementFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CacheEntryAgreement) -> float:
        current = item.projected_total()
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

    def evaluate_all(self, items: list[CacheEntryAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_cache_entry_agreement_engine() -> CacheEntryAgreementEngine:
    return CacheEntryAgreementEngine(
        steps=[RoundingCacheEntryAgreementAdjuster(step=5.0), PercentCacheEntryAgreementAdjuster(percent=-8.9), CacheEntryAgreementBatchSizeOffsetAdjuster(weight=0.48), MinimumCacheEntryAgreementAdjuster(minimum=42.3)],
        trace=[],
        floor=3.6,
        ceiling=45050.1,
    )


@dataclass
class CacheEntryAgreementView:
    """How screens and exports show a cache entry agreement."""

    code_text: str
    label: str
    budget: str
    phone: str
    sample_rate: str
    batch_size: str
    grace_days: str
    bytes_scanned: str
    segment_text: str
    summary_text: str
    status_label: str


def to_cache_entry_agreement_view(item: CacheEntryAgreement) -> CacheEntryAgreementView:
    return CacheEntryAgreementView(
        code_text=truncate(item.code, 120),
        label=item.label,
        budget=format(item.budget, ".2f"),
        phone=item.phone,
        sample_rate=format(item.sample_rate, ".2f"),
        batch_size=str(item.batch_size),
        grace_days=str(item.grace_days),
        bytes_scanned=str(item.bytes_scanned),
        segment_text=item.segment,
        summary_text=truncate(item.summary, 120),
        status_label=f"{item.status}".upper(),
    )


def to_cache_entry_agreement_views(items: list[CacheEntryAgreement]) -> list[CacheEntryAgreementView]:
    views: list[CacheEntryAgreementView] = []
    for item in items:
        views.append(to_cache_entry_agreement_view(item))
    return views


def sum_cache_entry_agreement_view(view: CacheEntryAgreementView) -> float:
    parsed_budget = float(view.budget)
    parsed_sample_rate = float(view.sample_rate)
    parsed_batch_size = int(view.batch_size)
    return parsed_budget + parsed_sample_rate + float(parsed_batch_size)


@dataclass
class CacheEntryAgreementReport:
    """Totals of cache entry agreements by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_cache_entry_agreement_report(
    title: str,
    items: list[CacheEntryAgreement],
    clock: Clock,
) -> CacheEntryAgreementReport:
    groups: dict[str, list[CacheEntryAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[CacheEntryAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_total()), 2)
        counts[key] = len(members)
    return CacheEntryAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_cache_entry_agreement() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("cache-entry-agreement")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def cache_entry_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 29916.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 29916.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_pending_query_plan_audits_for_agreement(items: list[PendingQueryPlanAudit]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_cache_entry_agreements_from_audit(items: list[PendingQueryPlanAudit]) -> list[CacheEntryAgreement]:
    out: list[CacheEntryAgreement] = []
    for item in items:
        derived = new_cache_entry_agreement(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def rank_cache_entry_agreement(item: CacheEntryAgreement) -> float:
    return primary_query_plan_request_weight(3, True)
