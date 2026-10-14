"""Idle cluster claims: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class IdleClusterClaimStatus(StrEnum):
    """Where a idle cluster claim is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class IdleClusterClaim:
    """One idle cluster claim, with what the planners need to act on it."""

    code: str
    title: str
    minimum: float
    budget: float
    currency: str
    summary: str
    phone: str
    accuracy: float
    priority: int
    dataset_id: str
    archived: bool
    status: IdleClusterClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case IdleClusterClaimStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: IdleClusterClaimStatus) -> bool:
        match self.status:
            case IdleClusterClaimStatus.OPEN:
                match next_:
                    case IdleClusterClaimStatus.REOPENED:
                        return True
                return False
            case IdleClusterClaimStatus.IN_REVIEW:
                match next_:
                    case IdleClusterClaimStatus.RESOLVED | IdleClusterClaimStatus.REOPENED:
                        return True
                return False
            case IdleClusterClaimStatus.RESOLVED:
                match next_:
                    case IdleClusterClaimStatus.REOPENED | IdleClusterClaimStatus.ARCHIVED:
                        return True
                return False
            case IdleClusterClaimStatus.REOPENED:
                match next_:
                    case IdleClusterClaimStatus.ARCHIVED:
                        return True
                return False
        return False

    def move_to(self, next_: IdleClusterClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"idle cluster claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def weighted_exposure(self) -> float:
        return round(float(self.priority) + self.budget, 2)

    def copy(self) -> IdleClusterClaim:
        return IdleClusterClaim(
            code=self.code,
            title=self.title,
            minimum=self.minimum,
            budget=self.budget,
            currency=self.currency,
            summary=self.summary,
            phone=self.phone,
            accuracy=self.accuracy,
            priority=self.priority,
            dataset_id=self.dataset_id,
            archived=self.archived,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_idle_cluster_claim(code: str, title: str) -> IdleClusterClaim:
    """Starts a idle cluster claim in status open."""
    return IdleClusterClaim(
        code=code,
        title=title,
        minimum=0.0,
        budget=0.0,
        currency="",
        summary="",
        phone="",
        accuracy=0.0,
        priority=0,
        dataset_id="",
        archived=False,
        status=IdleClusterClaimStatus.OPEN,
    )


class IdleClusterClaimRule(Protocol):
    """A rule a idle cluster claim must pass. Check returns its problems, or none."""

    def check(self, item: IdleClusterClaim) -> list[str]: ...


@dataclass
class IdleClusterClaimAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: IdleClusterClaim) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is inconsistent"]
        return []


@dataclass
class IdleClusterClaimMinimumRangeRule:
    min: float
    max: float

    def check(self, item: IdleClusterClaim) -> list[str]:
        value = item.minimum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"minimum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"minimum {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterClaimSummaryLengthRule:
    max_length: int

    def check(self, item: IdleClusterClaim) -> list[str]:
        size = len(item.summary)
        if size > self.max_length:
            return [f"summary is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class IdleClusterClaimRequiredSummaryRule:
    message: str

    def check(self, item: IdleClusterClaim) -> list[str]:
        if item.summary.strip() == "":
            return [self.message]
        return []


@dataclass
class IdleClusterClaimPriorityRangeRule:
    min: int
    max: int

    def check(self, item: IdleClusterClaim) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class IdleClusterClaimValidator:
    """Runs every rule of a idle cluster claim."""

    rules: list[IdleClusterClaimRule]

    def validate(self, item: IdleClusterClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: IdleClusterClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[IdleClusterClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_idle_cluster_claim_validator() -> IdleClusterClaimValidator:
    return IdleClusterClaimValidator(
        rules=[IdleClusterClaimAllowedDatasetIdRule(allowed=["scheduled", "pending", "primary"]), IdleClusterClaimMinimumRangeRule(min=5.4, max=843.8), IdleClusterClaimSummaryLengthRule(max_length=120), IdleClusterClaimRequiredSummaryRule(message="idle cluster claim needs an entry"), IdleClusterClaimPriorityRangeRule(min=120, max=3600)],
    )


class IdleClusterClaimModifier(Protocol):
    """One step of the idle cluster claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: IdleClusterClaim, value: float) -> float: ...


@dataclass
class RoundingIdleClusterClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: IdleClusterClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumIdleClusterClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: IdleClusterClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TitleIdleClusterClaimAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by title"

    def adjust(self, item: IdleClusterClaim, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentIdleClusterClaimAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: IdleClusterClaim, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapIdleClusterClaimAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: IdleClusterClaim, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredIdleClusterClaimAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: IdleClusterClaim, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class IdleClusterClaimEngine:
    """Runs the idle cluster claim steps in order and keeps a trace of each."""

    steps: list[IdleClusterClaimModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: IdleClusterClaim) -> float:
        current = item.weighted_exposure()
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

    def evaluate_all(self, items: list[IdleClusterClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_idle_cluster_claim_engine() -> IdleClusterClaimEngine:
    return IdleClusterClaimEngine(
        steps=[RoundingIdleClusterClaimAdjuster(step=0.25), MinimumIdleClusterClaimAdjuster(minimum=20.9), TitleIdleClusterClaimAdjuster(factors={"online": 1.29, "retail": 0.79, "north": 0.97}), PercentIdleClusterClaimAdjuster(percent=-23.4), CapIdleClusterClaimAdjuster(cap=48438.0), TieredIdleClusterClaimAdjuster(bounds=[458.0, 6317.0], rates=[1.13, 0.95])],
        trace=[],
        floor=5.0,
        ceiling=21221.2,
    )


@dataclass
class IdleClusterClaimView:
    """How screens and exports show a idle cluster claim."""

    code: str
    title: str
    minimum: str
    budget_text: str
    currency_text: str
    summary: str
    phone_text: str
    accuracy: str
    priority: str
    dataset_id: str
    archived: str
    status_label: str


def to_idle_cluster_claim_view(item: IdleClusterClaim) -> IdleClusterClaimView:
    return IdleClusterClaimView(
        code=item.code,
        title=truncate(item.title, 120),
        minimum=format(item.minimum, ".2f"),
        budget_text=format(item.budget, ".2f"),
        currency_text=item.currency,
        summary=item.summary,
        phone_text=item.phone,
        accuracy=format(item.accuracy, ".2f"),
        priority=str(item.priority),
        dataset_id=truncate(item.dataset_id, 120),
        archived=f"{item.archived}",
        status_label=f"{item.status}".upper(),
    )


def to_idle_cluster_claim_views(items: list[IdleClusterClaim]) -> list[IdleClusterClaimView]:
    views: list[IdleClusterClaimView] = []
    for item in items:
        views.append(to_idle_cluster_claim_view(item))
    return views


def sum_idle_cluster_claim_view(view: IdleClusterClaimView) -> float:
    parsed_minimum = float(view.minimum)
    parsed_budget = float(view.budget_text)
    parsed_accuracy = float(view.accuracy)
    return parsed_minimum + parsed_budget + parsed_accuracy


@dataclass
class IdleClusterClaimReport:
    """Totals of idle cluster claims by title."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["title", "count", "total", "share"])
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


def build_idle_cluster_claim_report(
    title: str,
    items: list[IdleClusterClaim],
    clock: Clock,
) -> IdleClusterClaimReport:
    groups: dict[str, list[IdleClusterClaim]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[IdleClusterClaim] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_exposure()), 2)
        counts[key] = len(members)
    return IdleClusterClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_idle_cluster_claim_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def idle_cluster_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 38366.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 38366.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_idle_cluster_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("idle-cluster-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls
