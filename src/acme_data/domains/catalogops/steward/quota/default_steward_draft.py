"""Default steward drafts: the record, its calculation, reports, policies, and what it derives from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.domain.baseline.batched_domain_baseline import BatchedDomainBaseline
from acme_data.domains.catalogops.domain.baseline.regional_domain_baseline import regional_domain_baseline_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultStewardDraftStatus(StrEnum):
    """Where a default steward draft is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class DefaultStewardDraft:
    """One default steward draft, with what the planners need to act on it."""

    code: str
    name: str
    freshness_hours: int
    quantity: int
    ends_at: int
    ratio: float
    job_id: str
    owner_id: str
    description: str
    status: DefaultStewardDraftStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultStewardDraftStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: DefaultStewardDraftStatus) -> bool:
        match self.status:
            case DefaultStewardDraftStatus.PLANNED:
                match next_:
                    case DefaultStewardDraftStatus.COMPLETED | DefaultStewardDraftStatus.CANCELLED:
                        return True
                return False
            case DefaultStewardDraftStatus.SCHEDULED:
                match next_:
                    case DefaultStewardDraftStatus.COMPLETED | DefaultStewardDraftStatus.CANCELLED:
                        return True
                return False
            case DefaultStewardDraftStatus.IN_PROGRESS:
                match next_:
                    case DefaultStewardDraftStatus.COMPLETED | DefaultStewardDraftStatus.CANCELLED:
                        return True
                return False
            case DefaultStewardDraftStatus.COMPLETED:
                return next_ == DefaultStewardDraftStatus.CANCELLED
        return False

    def move_to(self, next_: DefaultStewardDraftStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default steward draft {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())

    def label(self) -> str:
        return f"{'default steward draft'} {self.code}"

    def adjusted_value(self) -> float:
        return round(float(self.freshness_hours) + float(self.ends_at), 2)

    def copy(self) -> DefaultStewardDraft:
        return DefaultStewardDraft(
            code=self.code,
            name=self.name,
            freshness_hours=self.freshness_hours,
            quantity=self.quantity,
            ends_at=self.ends_at,
            ratio=self.ratio,
            job_id=self.job_id,
            owner_id=self.owner_id,
            description=self.description,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_default_steward_draft(code: str, name: str) -> DefaultStewardDraft:
    """Starts a default steward draft in status planned."""
    return DefaultStewardDraft(
        code=code,
        name=name,
        freshness_hours=0,
        quantity=0,
        ends_at=0,
        ratio=0.0,
        job_id="",
        owner_id="",
        description="",
        status=DefaultStewardDraftStatus.PLANNED,
    )


class DefaultStewardDraftModifier(Protocol):
    """One step of the default steward draft calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultStewardDraft, value: float) -> float: ...


@dataclass
class DefaultStewardDraftRatioOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus ratio times {self.weight}"

    def adjust(self, item: DefaultStewardDraft, value: float) -> float:
        return value + item.ratio * self.weight


@dataclass
class PercentDefaultStewardDraftAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultStewardDraft, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class NameDefaultStewardDraftAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: DefaultStewardDraft, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedDefaultStewardDraftAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultStewardDraft, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultStewardDraftEngine:
    """Runs the default steward draft steps in order and keeps a trace of each."""

    steps: list[DefaultStewardDraftModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultStewardDraft) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[DefaultStewardDraft]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_steward_draft_engine(flags: Registry) -> DefaultStewardDraftEngine:
    return DefaultStewardDraftEngine(
        steps=[DefaultStewardDraftRatioOffsetAdjuster(weight=1.51), PercentDefaultStewardDraftAdjuster(percent=-17.7), NameDefaultStewardDraftAdjuster(factors={"south": 1.18}), FlaggedDefaultStewardDraftAdjuster(flags=flags, flag="default-steward-draft-rolling", percent=4.3)],
        trace=[],
        floor=3.6,
        ceiling=20900.9,
    )


@dataclass
class DefaultStewardDraftReport:
    """Totals of default steward drafts by name."""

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


def build_default_steward_draft_report(
    title: str,
    items: list[DefaultStewardDraft],
    clock: Clock,
) -> DefaultStewardDraftReport:
    groups: dict[str, list[DefaultStewardDraft]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultStewardDraft] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.adjusted_value()), 2)
        counts[key] = len(members)
    return DefaultStewardDraftReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_default_steward_draft() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-steward-draft")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def default_steward_draft_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def default_steward_draft_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 2.24
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def default_steward_draft_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 63941.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 63941.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_batched_domain_baselines_for_draft(items: list[BatchedDomainBaseline]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_default_steward_drafts_from_baseline(items: list[BatchedDomainBaseline]) -> list[DefaultStewardDraft]:
    out: list[DefaultStewardDraft] = []
    for item in items:
        derived = new_default_steward_draft(item.code + "-next", item.label())
        out.append(derived)
    return out


def allocate_default_steward_draft(item: DefaultStewardDraft) -> float:
    return regional_domain_baseline_weight(5, True)
