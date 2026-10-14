"""Primary schema quotas: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PrimarySchemaQuotaStatus(StrEnum):
    """Where a primary schema quota is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class PrimarySchemaQuota:
    """One primary schema quota, with what the planners need to act on it."""

    code: str
    name: str
    retries: int
    version: int
    pinned: bool
    budget: float
    accuracy: float
    starts_at: int
    visible: bool
    title: str
    status: PrimarySchemaQuotaStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PrimarySchemaQuotaStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: PrimarySchemaQuotaStatus) -> bool:
        match self.status:
            case PrimarySchemaQuotaStatus.OPEN:
                match next_:
                    case PrimarySchemaQuotaStatus.ARCHIVED:
                        return True
                return False
            case PrimarySchemaQuotaStatus.IN_REVIEW:
                return next_ == PrimarySchemaQuotaStatus.REOPENED or next_ == PrimarySchemaQuotaStatus.ARCHIVED
            case PrimarySchemaQuotaStatus.RESOLVED:
                return next_ == PrimarySchemaQuotaStatus.REOPENED or next_ == PrimarySchemaQuotaStatus.ARCHIVED
            case PrimarySchemaQuotaStatus.REOPENED:
                match next_:
                    case PrimarySchemaQuotaStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: PrimarySchemaQuotaStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"primary schema quota {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def effective_total(self) -> float:
        return round(float(self.starts_at) + self.accuracy, 2)

    def copy(self) -> PrimarySchemaQuota:
        return PrimarySchemaQuota(
            code=self.code,
            name=self.name,
            retries=self.retries,
            version=self.version,
            pinned=self.pinned,
            budget=self.budget,
            accuracy=self.accuracy,
            starts_at=self.starts_at,
            visible=self.visible,
            title=self.title,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_primary_schema_quota(code: str, name: str) -> PrimarySchemaQuota:
    """Starts a primary schema quota in status open."""
    return PrimarySchemaQuota(
        code=code,
        name=name,
        retries=0,
        version=0,
        pinned=False,
        budget=0.0,
        accuracy=0.0,
        starts_at=0,
        visible=False,
        title="",
        status=PrimarySchemaQuotaStatus.OPEN,
    )


class PrimarySchemaQuotaRule(Protocol):
    """A rule a primary schema quota must pass. Check returns its problems, or none."""

    def check(self, item: PrimarySchemaQuota) -> list[str]: ...


@dataclass
class PrimarySchemaQuotaAllowedCodeRule:
    allowed: list[str]

    def check(self, item: PrimarySchemaQuota) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is duplicated"]
        return []


@dataclass
class PrimarySchemaQuotaRequiredCodeRule:
    message: str

    def check(self, item: PrimarySchemaQuota) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class PrimarySchemaQuotaAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: PrimarySchemaQuota) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class PrimarySchemaQuotaRetriesRangeRule:
    min: int
    max: int

    def check(self, item: PrimarySchemaQuota) -> list[str]:
        value = item.retries
        problems: list[str] = []
        if value < self.min:
            problems.append(f"retries {value} is below {self.min}")
        if value > self.max:
            problems.append(f"retries {value} is above {self.max}")
        return problems


@dataclass
class PrimarySchemaQuotaValidator:
    """Runs every rule of a primary schema quota."""

    rules: list[PrimarySchemaQuotaRule]

    def validate(self, item: PrimarySchemaQuota) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PrimarySchemaQuota) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PrimarySchemaQuota]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_primary_schema_quota_validator() -> PrimarySchemaQuotaValidator:
    return PrimarySchemaQuotaValidator(
        rules=[PrimarySchemaQuotaAllowedCodeRule(allowed=["default", "global"]), PrimarySchemaQuotaRequiredCodeRule(message="primary schema quota needs a value"), PrimarySchemaQuotaAccuracyRangeRule(min=0.9, max=2457.0), PrimarySchemaQuotaRetriesRangeRule(min=16, max=255)],
    )


class PrimarySchemaQuotaStep(Protocol):
    """One step of the primary schema quota calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PrimarySchemaQuota, value: float) -> float: ...


@dataclass
class TieredPrimarySchemaQuotaAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PrimarySchemaQuota, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumPrimarySchemaQuotaAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PrimarySchemaQuota, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PercentPrimarySchemaQuotaAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: PrimarySchemaQuota, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingPrimarySchemaQuotaAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PrimarySchemaQuota, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class PrimarySchemaQuotaBudgetOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus budget times {self.weight}"

    def adjust(self, item: PrimarySchemaQuota, value: float) -> float:
        return value + item.budget * self.weight


@dataclass
class PrimarySchemaQuotaEngine:
    """Runs the primary schema quota steps in order and keeps a trace of each."""

    steps: list[PrimarySchemaQuotaStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PrimarySchemaQuota) -> float:
        current = item.effective_total()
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

    def evaluate_all(self, items: list[PrimarySchemaQuota]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_primary_schema_quota_engine() -> PrimarySchemaQuotaEngine:
    return PrimarySchemaQuotaEngine(
        steps=[TieredPrimarySchemaQuotaAdjuster(bounds=[613.0, 6387.0], rates=[1.2, 1.02]), MinimumPrimarySchemaQuotaAdjuster(minimum=43.1), PercentPrimarySchemaQuotaAdjuster(percent=-23.2), RoundingPrimarySchemaQuotaAdjuster(step=0.25), PrimarySchemaQuotaBudgetOffsetAdjuster(weight=2.0)],
        trace=[],
        floor=4.7,
        ceiling=61794.1,
    )


@dataclass
class PrimarySchemaQuotaView:
    """How screens and exports show a primary schema quota."""

    code: str
    name: str
    retries: str
    version_text: str
    pinned: str
    budget: str
    accuracy: str
    starts_at: str
    visible: str
    title: str
    status_label: str


def to_primary_schema_quota_view(item: PrimarySchemaQuota) -> PrimarySchemaQuotaView:
    return PrimarySchemaQuotaView(
        code=item.code,
        name=item.name,
        retries=str(item.retries),
        version_text=str(item.version),
        pinned=f"{item.pinned}",
        budget=format(item.budget, ".2f"),
        accuracy=format(item.accuracy, ".2f"),
        starts_at=str(item.starts_at),
        visible=f"{item.visible}",
        title=item.title,
        status_label=f"{item.status}".upper(),
    )


def to_primary_schema_quota_views(items: list[PrimarySchemaQuota]) -> list[PrimarySchemaQuotaView]:
    views: list[PrimarySchemaQuotaView] = []
    for item in items:
        views.append(to_primary_schema_quota_view(item))
    return views


def sum_primary_schema_quota_view(view: PrimarySchemaQuotaView) -> float:
    parsed_retries = int(view.retries)
    parsed_version = int(view.version_text)
    parsed_budget = float(view.budget)
    return float(parsed_retries) + float(parsed_version) + parsed_budget


@dataclass
class PrimarySchemaQuotaReport:
    """Totals of primary schema quotas by name."""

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


def build_primary_schema_quota_report(
    title: str,
    items: list[PrimarySchemaQuota],
    clock: Clock,
) -> PrimarySchemaQuotaReport:
    groups: dict[str, list[PrimarySchemaQuota]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PrimarySchemaQuota] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_total()), 2)
        counts[key] = len(members)
    return PrimarySchemaQuotaReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_primary_schema_quota_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_primary_schema_quota() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("primary-schema-quota")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def primary_schema_quota_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def primary_schema_quota_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 33925.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 33925.0:
            break
        spent += amount
        accepted += 1
    return accepted
