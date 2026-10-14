"""Query cost claims: the record, its validation rules, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.policy.query_cost_entry import QueryCostEntry
from acme_data.domains.costops.query_cost.policy.query_cost_policy import normalize_query_cost_policy_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, clamp_float, percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QueryCostClaimStatus(StrEnum):
    """Where a query cost claim is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class QueryCostClaim:
    """One query cost claim, with what the planners need to act on it."""

    code: str
    name: str
    unit: str
    owner_team: str
    limit: int
    status: QueryCostClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QueryCostClaimStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: QueryCostClaimStatus) -> bool:
        match self.status:
            case QueryCostClaimStatus.CREATED:
                return next_ == QueryCostClaimStatus.VALIDATED
            case QueryCostClaimStatus.VALIDATED:
                return next_ == QueryCostClaimStatus.PUBLISHED or next_ == QueryCostClaimStatus.RETIRED
            case QueryCostClaimStatus.PUBLISHED:
                match next_:
                    case QueryCostClaimStatus.RETIRED:
                        return True
                return False
        return False

    def move_to(self, next_: QueryCostClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"query cost claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return float(self.limit)

    def copy(self) -> QueryCostClaim:
        return QueryCostClaim(
            code=self.code,
            name=self.name,
            unit=self.unit,
            owner_team=self.owner_team,
            limit=self.limit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_query_cost_claim(code: str, name: str) -> QueryCostClaim:
    """Starts a query cost claim in status created."""
    return QueryCostClaim(
        code=code,
        name=name,
        unit="",
        owner_team="",
        limit=0,
        status=QueryCostClaimStatus.CREATED,
    )


class QueryCostClaimRule(Protocol):
    """A rule a query cost claim must pass. Check returns its problems, or none."""

    def check(self, item: QueryCostClaim) -> list[str]: ...


@dataclass
class QueryCostClaimOwnerTeamLengthRule:
    max_length: int

    def check(self, item: QueryCostClaim) -> list[str]:
        size = len(item.owner_team)
        if size > self.max_length:
            return [f"owner team is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QueryCostClaimLimitRangeRule:
    min: int
    max: int

    def check(self, item: QueryCostClaim) -> list[str]:
        value = item.limit
        if value < self.min or value > self.max:
            return [f"limit {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QueryCostClaimCodePrefixRule:
    prefix: str

    def check(self, item: QueryCostClaim) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class QueryCostClaimValidator:
    """Runs every rule of a query cost claim."""

    rules: list[QueryCostClaimRule]

    def validate(self, item: QueryCostClaim) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QueryCostClaim) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QueryCostClaim]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_query_cost_claim_validator() -> QueryCostClaimValidator:
    return QueryCostClaimValidator(
        rules=[QueryCostClaimOwnerTeamLengthRule(max_length=3600), QueryCostClaimLimitRangeRule(min=16, max=3600), QueryCostClaimCodePrefixRule(prefix="OPS")],
    )


class QueryCostClaimStep(Protocol):
    """One step of the query cost claim calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QueryCostClaim, value: float) -> float: ...


@dataclass
class RoundingQueryCostClaimAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: QueryCostClaim, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumQueryCostClaimAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: QueryCostClaim, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class QueryCostClaimLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: QueryCostClaim, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class QueryCostClaimEngine:
    """Runs the query cost claim steps in order and keeps a trace of each."""

    steps: list[QueryCostClaimStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: QueryCostClaim) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[QueryCostClaim]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_query_cost_claim_engine() -> QueryCostClaimEngine:
    return QueryCostClaimEngine(
        steps=[RoundingQueryCostClaimAdjuster(step=0.1), MinimumQueryCostClaimAdjuster(minimum=46.3), QueryCostClaimLimitOffsetAdjuster(weight=0.02)],
        trace=[],
        floor=2.1,
        ceiling=57671.6,
    )


@dataclass
class QueryCostClaimView:
    """How screens and exports show a query cost claim."""

    code_text: str
    name: str
    unit: str
    owner_team: str
    limit: str
    status_label: str


def to_query_cost_claim_view(item: QueryCostClaim) -> QueryCostClaimView:
    return QueryCostClaimView(
        code_text=truncate(item.code, 40),
        name=item.name,
        unit=truncate(item.unit, 40),
        owner_team=item.owner_team,
        limit=str(item.limit),
        status_label=f"{item.status}".upper(),
    )


def to_query_cost_claim_views(items: list[QueryCostClaim]) -> list[QueryCostClaimView]:
    views: list[QueryCostClaimView] = []
    for item in items:
        views.append(to_query_cost_claim_view(item))
    return views


def sum_query_cost_claim_view(view: QueryCostClaimView) -> float:
    parsed_limit = int(view.limit)
    return float(parsed_limit)


@dataclass
class QueryCostClaimReport:
    """Totals of query cost claims by unit."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["unit", "count", "total", "share"])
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


def build_query_cost_claim_report(title: str, items: list[QueryCostClaim], clock: Clock) -> QueryCostClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return QueryCostClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_query_cost_claim_code(code: str) -> str:
    """Puts a query cost claim code in its canonical QCC- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QCC-"):
        return clean
    return f"QCC-{clean.replace(' ', '-')}"


def query_cost_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.22
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def query_cost_claim_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def classify_query_cost_claim(score: float) -> str:
    """Names the band a query cost claim score falls in."""
    if score < 27.6:
        return "critical"
    if score < 27.6:
        return "low"
    return "elevated"


def summarize_query_cost_entries_for_claim(items: list[QueryCostEntry]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_query_cost_claims_from_entry(items: list[QueryCostEntry]) -> list[QueryCostClaim]:
    out: list[QueryCostClaim] = []
    for item in items:
        derived = new_query_cost_claim(item.code + "-copy", item.label())
        out.append(derived)
    return out


def resolve_query_cost_claim(item: QueryCostClaim) -> str:
    return normalize_query_cost_policy_code(item.code)
