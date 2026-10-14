"""Global query plan claims: the record, its views, reports, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.domains.semantic.cache_entry.manifests.cache_entry_item import normalize_cache_entry_item_code
from acme_data.domains.semantic.cache_entry.manifests.manual_cache_entry_assignment import (
    ManualCacheEntryAssignment,
)
from acme_data.domains.semantic.query_plan.plan_exception.legacy_query_plan_exception import (
    classify_legacy_query_plan_exception,
)
from acme_data.domains.semantic.query_plan.plan_exception.query_plan_assignment import QueryPlanAssignment
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class GlobalQueryPlanClaimStatus(StrEnum):
    """Where a global query plan claim is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class GlobalQueryPlanClaim:
    """The record of a global query plan claim and its current status."""

    code: str
    title: str
    tags: list[str]
    version: int
    minimum: float
    label: str
    column: str
    rate: float
    schema_version: int
    status: GlobalQueryPlanClaimStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalQueryPlanClaimStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: GlobalQueryPlanClaimStatus) -> bool:
        match self.status:
            case GlobalQueryPlanClaimStatus.PROPOSED:
                return next_ == GlobalQueryPlanClaimStatus.REJECTED or next_ == GlobalQueryPlanClaimStatus.WITHDRAWN
            case GlobalQueryPlanClaimStatus.APPROVED:
                return next_ == GlobalQueryPlanClaimStatus.REJECTED or next_ == GlobalQueryPlanClaimStatus.WITHDRAWN
            case GlobalQueryPlanClaimStatus.REJECTED:
                match next_:
                    case GlobalQueryPlanClaimStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalQueryPlanClaimStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global query plan claim {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} ({self.title})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def adjusted_total(self) -> float:
        return round(self.minimum - self.rate, 2)

    def copy(self) -> GlobalQueryPlanClaim:
        return GlobalQueryPlanClaim(
            code=self.code,
            title=self.title,
            tags=self.tags,
            version=self.version,
            minimum=self.minimum,
            label=self.label,
            column=self.column,
            rate=self.rate,
            schema_version=self.schema_version,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.title)


def new_global_query_plan_claim(code: str, title: str) -> GlobalQueryPlanClaim:
    """Starts a global query plan claim in status proposed."""
    return GlobalQueryPlanClaim(
        code=code,
        title=title,
        tags=[],
        version=0,
        minimum=0.0,
        label="",
        column="",
        rate=0.0,
        schema_version=0,
        status=GlobalQueryPlanClaimStatus.PROPOSED,
    )


@dataclass
class GlobalQueryPlanClaimView:
    """How screens and exports show a global query plan claim."""

    code: str
    title: str
    version: str
    minimum: str
    label: str
    column: str
    rate: str
    schema_version: str
    status_label: str


def to_global_query_plan_claim_view(item: GlobalQueryPlanClaim) -> GlobalQueryPlanClaimView:
    return GlobalQueryPlanClaimView(
        code=item.code,
        title=truncate(item.title, 40),
        version=str(item.version),
        minimum=format(item.minimum, ".2f"),
        label=truncate(item.label, 120),
        column=truncate(item.column, 64),
        rate=format(item.rate, ".2f"),
        schema_version=str(item.schema_version),
        status_label=f"{item.status}".upper(),
    )


def to_global_query_plan_claim_views(items: list[GlobalQueryPlanClaim]) -> list[GlobalQueryPlanClaimView]:
    views: list[GlobalQueryPlanClaimView] = []
    for item in items:
        views.append(to_global_query_plan_claim_view(item))
    return views


def sum_global_query_plan_claim_view(view: GlobalQueryPlanClaimView) -> float:
    parsed_version = int(view.version)
    parsed_minimum = float(view.minimum)
    parsed_rate = float(view.rate)
    return float(parsed_version) + parsed_minimum + parsed_rate


@dataclass
class GlobalQueryPlanClaimReport:
    """Totals of global query plan claims by title."""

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


def build_global_query_plan_claim_report(
    title: str,
    items: list[GlobalQueryPlanClaim],
    clock: Clock,
) -> GlobalQueryPlanClaimReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return GlobalQueryPlanClaimReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_query_plan_claim_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 99)) * 1.38
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def global_query_plan_claim_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 59572.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 59572.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_global_query_plan_claim() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-query-plan-claim")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def global_query_plan_claim_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"


def summarize_manual_cache_entry_assignments_for_claim(items: list[ManualCacheEntryAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_total()
    return totals


def derive_global_query_plan_claims_from_assignment(
    items: list[ManualCacheEntryAssignment],
) -> list[GlobalQueryPlanClaim]:
    out: list[GlobalQueryPlanClaim] = []
    for item in items:
        derived = new_global_query_plan_claim(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def resolve_global_query_plan_claim(item: GlobalQueryPlanClaim) -> str:
    return normalize_cache_entry_item_code(item.code)


def summarize_query_plan_assignments_for_claim(items: list[QueryPlanAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_global_query_plan_claims_from_assignment_extra(
    items: list[QueryPlanAssignment],
) -> list[GlobalQueryPlanClaim]:
    out: list[GlobalQueryPlanClaim] = []
    for item in items:
        derived = new_global_query_plan_claim(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def rank_global_query_plan_claim(item: GlobalQueryPlanClaim) -> str:
    return classify_legacy_query_plan_exception(item.adjusted_total())
