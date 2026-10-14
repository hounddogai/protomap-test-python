"""Primary query cost claims: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.manifests.strict_query_cost_checkpoint import (
    strict_query_cost_checkpoint_weight,
)
from acme_data.domains.costops.query_cost.manifests.tiered_query_cost_batch import TieredQueryCostBatch
from acme_data.domains.costops.storage_tier.mapping.storage_tier_schedule import (
    StorageTierSchedule,
    storage_tier_schedule_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimaryQueryCostClaimStatus(StrEnum):
    """Where a primary query cost claim is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class PrimaryQueryCostClaim:
    """A primary query cost claim. Its code is unique within a tenant."""

    code: str
    label: str
    approved: bool
    grace_days: int
    priority: int
    pinned: bool
    name: str
    status: PrimaryQueryCostClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimaryQueryCostClaimStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: PrimaryQueryCostClaimStatus) -> bool:
        match self.status:
            case PrimaryQueryCostClaimStatus.IDLE:
                match next_:
                    case PrimaryQueryCostClaimStatus.READY | PrimaryQueryCostClaimStatus.STOPPED:
                        return True
                return False
            case PrimaryQueryCostClaimStatus.WARMING:
                return next_ == PrimaryQueryCostClaimStatus.READY
            case PrimaryQueryCostClaimStatus.READY:
                return next_ == PrimaryQueryCostClaimStatus.DRAINING or next_ == PrimaryQueryCostClaimStatus.STOPPED
            case PrimaryQueryCostClaimStatus.DRAINING:
                match next_:
                    case PrimaryQueryCostClaimStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimaryQueryCostClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary query cost claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'primary query cost claim'} {self.code}"

    def weighted_exposure(self) -> float:
        return round(float(self.priority) * float(self.grace_days), 2)

    def copy(self) -> PrimaryQueryCostClaim:
        return PrimaryQueryCostClaim(
            code=self.code,
            label=self.label,
            approved=self.approved,
            grace_days=self.grace_days,
            priority=self.priority,
            pinned=self.pinned,
            name=self.name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_primary_query_cost_claim(code: str, label: str) -> PrimaryQueryCostClaim:
    """Starts a primary query cost claim in status idle."""
    return PrimaryQueryCostClaim(
        code=code,
        label=label,
        approved=False,
        grace_days=0,
        priority=0,
        pinned=False,
        name="",
        status=PrimaryQueryCostClaimStatus.IDLE,
    )


class PrimaryQueryCostClaimRule(Protocol):
    """A rule a primary query cost claim must pass. Check returns its problems, or none."""

    def check(self, item: PrimaryQueryCostClaim) -> list[str]: ...


@dataclass
class PrimaryQueryCostClaimLabelLengthRule:
    max_length: int

    def check(self, item: PrimaryQueryCostClaim) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PrimaryQueryCostClaimApprovedGuardRule:
    limit: int

    def check(self, item: PrimaryQueryCostClaim) -> list[str]:
        if item.approved and item.grace_days > self.limit:
            return [f"grace days {item.grace_days} exceeds {self.limit} while approved"]
        return []


@dataclass
class PrimaryQueryCostClaimRequiredNameRule:
    message: str

    def check(self, item: PrimaryQueryCostClaim) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryCostClaimRequiredCodeRule:
    message: str

    def check(self, item: PrimaryQueryCostClaim) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryCostClaimRequiredLabelRule:
    message: str

    def check(self, item: PrimaryQueryCostClaim) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimaryQueryCostClaimValidator:
    """Runs every rule of a primary query cost claim."""

    rules: list[PrimaryQueryCostClaimRule]

    def validate(self, item: PrimaryQueryCostClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimaryQueryCostClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimaryQueryCostClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_query_cost_claim_validator() -> PrimaryQueryCostClaimValidator:
    return PrimaryQueryCostClaimValidator(
        rules=[PrimaryQueryCostClaimLabelLengthRule(max_length=3600), PrimaryQueryCostClaimApprovedGuardRule(limit=120), PrimaryQueryCostClaimRequiredNameRule(message="primary query cost claim needs an entry"), PrimaryQueryCostClaimRequiredCodeRule(message="primary query cost claim needs an entry"), PrimaryQueryCostClaimRequiredLabelRule(message="primary query cost claim needs an entry")],
    )


class PrimaryQueryCostClaimModifier(Protocol):
    """One step of the primary query cost claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimaryQueryCostClaim, value: float) -> float: ...


@dataclass
class LabelPrimaryQueryCostClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PrimaryQueryCostClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPrimaryQueryCostClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimaryQueryCostClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimaryQueryCostClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimaryQueryCostClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class FlaggedPrimaryQueryCostClaimAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PrimaryQueryCostClaim, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimaryQueryCostClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimaryQueryCostClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredPrimaryQueryCostClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimaryQueryCostClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PrimaryQueryCostClaimEngine:
    """Runs the primary query cost claim steps in order and keeps a trace of each."""

    steps: list[PrimaryQueryCostClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimaryQueryCostClaim) -> float:
        current = item.weighted_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[PrimaryQueryCostClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_query_cost_claim_engine(flags: Registry) -> PrimaryQueryCostClaimEngine:
    return PrimaryQueryCostClaimEngine(
        steps=[LabelPrimaryQueryCostClaimAdjuster(factors={"east": 1.24, "online": 0.72}), MinimumPrimaryQueryCostClaimAdjuster(minimum=9.4), PercentPrimaryQueryCostClaimAdjuster(percent=-17.6), FlaggedPrimaryQueryCostClaimAdjuster(flags=flags, flag="primary-query-cost-claim-legacy", percent=-1.6), RoundingPrimaryQueryCostClaimAdjuster(step=0.05), TieredPrimaryQueryCostClaimAdjuster(bounds=[6859.0, 7275.0, 7559.0, 9012.0], rates=[1.18, 0.8, 1.17, 1.01])],
        trace=[],
        floor=4.6,
        ceiling=93577.2,
    )


@dataclass
class PrimaryQueryCostClaimView:
    """How screens and exports show a primary query cost claim."""

    code_text: str
    label_text: str
    approved: str
    grace_days_text: str
    priority_text: str
    pinned_text: str
    name: str
    status_label: str


def to_primary_query_cost_claim_view(item: PrimaryQueryCostClaim) -> PrimaryQueryCostClaimView:
    return PrimaryQueryCostClaimView(
        code_text=item.code,
        label_text=item.label,
        approved=f"{item.approved}",
        grace_days_text=str(item.grace_days),
        priority_text=str(item.priority),
        pinned_text=f"{item.pinned}",
        name=item.name,
        status_label=f"{item.status}".upper(),
    )


def to_primary_query_cost_claim_views(items: list[PrimaryQueryCostClaim]) -> list[PrimaryQueryCostClaimView]:
    views: list[PrimaryQueryCostClaimView] = []
    for item in items:
        views.append(to_primary_query_cost_claim_view(item))
    return views


def sum_primary_query_cost_claim_view(view: PrimaryQueryCostClaimView) -> float:
    parsed_grace_days = int(view.grace_days_text)
    parsed_priority = int(view.priority_text)
    return float(parsed_grace_days) + float(parsed_priority)


@dataclass
class PrimaryQueryCostClaimReport:
    """Totals of primary query cost claims by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_primary_query_cost_claim_report(
    title: str,
    items: list[PrimaryQueryCostClaim],
    clock: Clock,
) -> PrimaryQueryCostClaimReport:
    groups: dict[str, list[PrimaryQueryCostClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimaryQueryCostClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return PrimaryQueryCostClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def primary_query_cost_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 89135.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 89135.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_primary_query_cost_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-query-cost-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_query_cost_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 60


def normalize_primary_query_cost_claim_code(code: str) -> str:
    """Puts a primary query cost claim code in its canonical PQCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PQCC-"):
        return clean
    return f"PQCC-{clean.replace(' ', '-')}"


def summarize_tiered_query_cost_batches_for_claim(items: list[TieredQueryCostBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_exposure()
    return totals


def derive_primary_query_cost_claims_from_batch(items: list[TieredQueryCostBatch]) -> list[PrimaryQueryCostClaim]:
    out: list[PrimaryQueryCostClaim] = []
    for item in items:
        derived = new_primary_query_cost_claim(item.code + "-draft", item.label())
        out.append(derived)
    return out


def match_primary_query_cost_claim(item: PrimaryQueryCostClaim) -> float:
    return strict_query_cost_checkpoint_weight(8, True)


def summarize_storage_tier_schedules_for_claim(items: list[StorageTierSchedule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_primary_query_cost_claims_from_schedule(items: list[StorageTierSchedule]) -> list[PrimaryQueryCostClaim]:
    out: list[PrimaryQueryCostClaim] = []
    for item in items:
        derived = new_primary_query_cost_claim(item.code + "-draft", item.display_label())
        out.append(derived)
    return out


def resolve_primary_query_cost_claim(item: PrimaryQueryCostClaim) -> str:
    return storage_tier_schedule_bucket(item.weighted_exposure())
