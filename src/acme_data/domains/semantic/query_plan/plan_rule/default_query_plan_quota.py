"""Default query plan quotas: the record, its validation rules, calculation, views, reports, policies, and what it
derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.query_plan.budget.pending_query_plan_reservation import (
    classify_pending_query_plan_reservation,
)
from acme_data.domains.semantic.query_plan.budget.query_plan_budget import QueryPlanBudget
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class DefaultQueryPlanQuotaStatus(StrEnum):
    """Where a default query plan quota is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class DefaultQueryPlanQuota:
    """A default query plan quota as the query plan team keeps it."""

    code: str
    name: str
    null_ratio: float
    bytes_scanned: int
    budget: float
    region: str
    capacity: int
    window_days: int
    ceiling: float
    sequence: int
    tags: list[str]
    status: DefaultQueryPlanQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case DefaultQueryPlanQuotaStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: DefaultQueryPlanQuotaStatus) -> bool:
        match self.status:
            case DefaultQueryPlanQuotaStatus.IDLE:
                match next_:
                    case DefaultQueryPlanQuotaStatus.DRAINING | DefaultQueryPlanQuotaStatus.STOPPED:
                        return True
                return False
            case DefaultQueryPlanQuotaStatus.WARMING:
                match next_:
                    case DefaultQueryPlanQuotaStatus.DRAINING:
                        return True
                return False
            case DefaultQueryPlanQuotaStatus.READY:
                match next_:
                    case DefaultQueryPlanQuotaStatus.DRAINING | DefaultQueryPlanQuotaStatus.STOPPED:
                        return True
                return False
            case DefaultQueryPlanQuotaStatus.DRAINING:
                return next_ == DefaultQueryPlanQuotaStatus.STOPPED
        return False

    def move_to(self, next_: DefaultQueryPlanQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"default query plan quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{'default query plan quota'} {self.code}"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def weighted_total(self) -> float:
        return round(float(self.bytes_scanned) + float(self.sequence), 2)

    def copy(self) -> DefaultQueryPlanQuota:
        return DefaultQueryPlanQuota(
            code=self.code,
            name=self.name,
            null_ratio=self.null_ratio,
            bytes_scanned=self.bytes_scanned,
            budget=self.budget,
            region=self.region,
            capacity=self.capacity,
            window_days=self.window_days,
            ceiling=self.ceiling,
            sequence=self.sequence,
            tags=self.tags,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_default_query_plan_quota(code: str, name: str) -> DefaultQueryPlanQuota:
    """Starts a default query plan quota in status idle."""
    return DefaultQueryPlanQuota(
        code=code,
        name=name,
        null_ratio=0.0,
        bytes_scanned=0,
        budget=0.0,
        region="",
        capacity=0,
        window_days=0,
        ceiling=0.0,
        sequence=0,
        tags=[],
        status=DefaultQueryPlanQuotaStatus.IDLE,
    )


class DefaultQueryPlanQuotaRule(Protocol):
    """A rule a default query plan quota must pass. Check returns its problems, or none."""

    def check(self, item: DefaultQueryPlanQuota) -> list[str]: ...


@dataclass
class DefaultQueryPlanQuotaNameLengthRule:
    max_length: int

    def check(self, item: DefaultQueryPlanQuota) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQueryPlanQuotaRequiredCodeRule:
    message: str

    def check(self, item: DefaultQueryPlanQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultQueryPlanQuotaRequiredNameRule:
    message: str

    def check(self, item: DefaultQueryPlanQuota) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class DefaultQueryPlanQuotaRegionLengthRule:
    max_length: int

    def check(self, item: DefaultQueryPlanQuota) -> list[str]:
        size = len(item.region)
        if size > self.max_length:
            return [f"region is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class DefaultQueryPlanQuotaValidator:
    """Runs every rule of a default query plan quota."""

    rules: list[DefaultQueryPlanQuotaRule]

    def validate(self, item: DefaultQueryPlanQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: DefaultQueryPlanQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[DefaultQueryPlanQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_default_query_plan_quota_validator() -> DefaultQueryPlanQuotaValidator:
    return DefaultQueryPlanQuotaValidator(
        rules=[DefaultQueryPlanQuotaNameLengthRule(max_length=32), DefaultQueryPlanQuotaRequiredCodeRule(message="default query plan quota needs a value"), DefaultQueryPlanQuotaRequiredNameRule(message="default query plan quota needs an entry"), DefaultQueryPlanQuotaRegionLengthRule(max_length=16)],
    )


class DefaultQueryPlanQuotaStep(Protocol):
    """One step of the default query plan quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: DefaultQueryPlanQuota, value: float) -> float: ...


@dataclass
class CapDefaultQueryPlanQuotaAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: DefaultQueryPlanQuota, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RoundingDefaultQueryPlanQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: DefaultQueryPlanQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class RegionDefaultQueryPlanQuotaAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: DefaultQueryPlanQuota, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentDefaultQueryPlanQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: DefaultQueryPlanQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredDefaultQueryPlanQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: DefaultQueryPlanQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedDefaultQueryPlanQuotaAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: DefaultQueryPlanQuota, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class DefaultQueryPlanQuotaEngine:
    """Runs the default query plan quota steps in order and keeps a trace of each."""

    steps: list[DefaultQueryPlanQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: DefaultQueryPlanQuota) -> float:
        current = item.weighted_total()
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

    def evaluate_all(self, items: list[DefaultQueryPlanQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_default_query_plan_quota_engine(flags: Registry) -> DefaultQueryPlanQuotaEngine:
    return DefaultQueryPlanQuotaEngine(
        steps=[CapDefaultQueryPlanQuotaAdjuster(cap=12388.0), RoundingDefaultQueryPlanQuotaAdjuster(step=1.0), RegionDefaultQueryPlanQuotaAdjuster(factors={"east": 0.78, "central": 1.39, "online": 0.77}), PercentDefaultQueryPlanQuotaAdjuster(percent=-23.1), TieredDefaultQueryPlanQuotaAdjuster(bounds=[5201.0, 8157.0], rates=[0.99, 1.16]), FlaggedDefaultQueryPlanQuotaAdjuster(flags=flags, flag="default-query-plan-quota-primary", percent=9.8)],
        trace=[],
        floor=4.5,
        ceiling=10980.2,
    )


@dataclass
class DefaultQueryPlanQuotaView:
    """How screens and exports show a default query plan quota."""

    code: str
    name: str
    null_ratio: str
    bytes_scanned_text: str
    budget_text: str
    region: str
    capacity: str
    window_days: str
    ceiling_text: str
    sequence: str
    status_label: str


def to_default_query_plan_quota_view(item: DefaultQueryPlanQuota) -> DefaultQueryPlanQuotaView:
    return DefaultQueryPlanQuotaView(
        code=item.code,
        name=item.name,
        null_ratio=format(item.null_ratio, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        budget_text=format(item.budget, ".2f"),
        region=item.region,
        capacity=str(item.capacity),
        window_days=str(item.window_days),
        ceiling_text=format(item.ceiling, ".2f"),
        sequence=str(item.sequence),
        status_label=f"{item.status}".upper(),
    )


def to_default_query_plan_quota_views(items: list[DefaultQueryPlanQuota]) -> list[DefaultQueryPlanQuotaView]:
    views: list[DefaultQueryPlanQuotaView] = []
    for item in items:
        views.append(to_default_query_plan_quota_view(item))
    return views


def sum_default_query_plan_quota_view(view: DefaultQueryPlanQuotaView) -> float:
    parsed_null_ratio = float(view.null_ratio)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    parsed_budget = float(view.budget_text)
    return parsed_null_ratio + float(parsed_bytes_scanned) + parsed_budget


@dataclass
class DefaultQueryPlanQuotaReport:
    """Totals of default query plan quotas by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_default_query_plan_quota_report(
    title: str,
    items: list[DefaultQueryPlanQuota],
    clock: Clock,
) -> DefaultQueryPlanQuotaReport:
    groups: dict[str, list[DefaultQueryPlanQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[DefaultQueryPlanQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_total()), 2)
        counts[key] = len(members)
    return DefaultQueryPlanQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def default_query_plan_quota_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 3600


def classify_default_query_plan_quota(score: float) -> str:
    """Names the band a default query plan quota score falls in."""
    if score < 74.2:
        return "elevated"
    if score < 82.1:
        return "high"
    return "watch"


def probe_default_query_plan_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("default-query-plan-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_query_plan_budgets_for_quota(items: list[QueryPlanBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_default_query_plan_quotas_from_budget(items: list[QueryPlanBudget]) -> list[DefaultQueryPlanQuota]:
    out: list[DefaultQueryPlanQuota] = []
    for item in items:
        derived = new_default_query_plan_quota(item.code + "-copy", item.label())
        out.append(derived)
    return out


def match_default_query_plan_quota(item: DefaultQueryPlanQuota) -> str:
    return classify_pending_query_plan_reservation(item.weighted_total())
