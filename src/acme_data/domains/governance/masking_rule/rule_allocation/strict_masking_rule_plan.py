"""Strict masking rule plans: the record, its views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class StrictMaskingRulePlanStatus(StrEnum):
    """Where a strict masking rule plan is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StrictMaskingRulePlan:
    """One strict masking rule plan, with what the planners need to act on it."""

    code: str
    name: str
    phone: str
    null_ratio: float
    minimum: float
    bytes_scanned: int
    status: StrictMaskingRulePlanStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictMaskingRulePlanStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StrictMaskingRulePlanStatus) -> bool:
        match self.status:
            case StrictMaskingRulePlanStatus.DRAFT:
                return next_ == StrictMaskingRulePlanStatus.ACTIVE or next_ == StrictMaskingRulePlanStatus.CLOSED
            case StrictMaskingRulePlanStatus.PENDING:
                return next_ == StrictMaskingRulePlanStatus.ACTIVE or next_ == StrictMaskingRulePlanStatus.SUSPENDED
            case StrictMaskingRulePlanStatus.ACTIVE:
                return next_ == StrictMaskingRulePlanStatus.SUSPENDED or next_ == StrictMaskingRulePlanStatus.CLOSED
            case StrictMaskingRulePlanStatus.SUSPENDED:
                match next_:
                    case StrictMaskingRulePlanStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictMaskingRulePlanStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict masking rule plan {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def weighted_load(self) -> float:
        return round(self.minimum * float(self.bytes_scanned), 2)

    def copy(self) -> StrictMaskingRulePlan:
        return StrictMaskingRulePlan(
            code=self.code,
            name=self.name,
            phone=self.phone,
            null_ratio=self.null_ratio,
            minimum=self.minimum,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_strict_masking_rule_plan(code: str, name: str) -> StrictMaskingRulePlan:
    """Starts a strict masking rule plan in status draft."""
    return StrictMaskingRulePlan(
        code=code,
        name=name,
        phone="",
        null_ratio=0.0,
        minimum=0.0,
        bytes_scanned=0,
        status=StrictMaskingRulePlanStatus.DRAFT,
    )


@dataclass
class StrictMaskingRulePlanView:
    """How screens and exports show a strict masking rule plan."""

    code: str
    name: str
    phone_text: str
    null_ratio_text: str
    minimum: str
    bytes_scanned_text: str
    status_label: str


def to_strict_masking_rule_plan_view(item: StrictMaskingRulePlan) -> StrictMaskingRulePlanView:
    return StrictMaskingRulePlanView(
        code=truncate(item.code, 64),
        name=item.name,
        phone_text=truncate(item.phone, 40),
        null_ratio_text=format(item.null_ratio, ".2f"),
        minimum=format(item.minimum, ".2f"),
        bytes_scanned_text=str(item.bytes_scanned),
        status_label=f"{item.status}".upper(),
    )


def to_strict_masking_rule_plan_views(items: list[StrictMaskingRulePlan]) -> list[StrictMaskingRulePlanView]:
    views: list[StrictMaskingRulePlanView] = []
    for item in items:
        views.append(to_strict_masking_rule_plan_view(item))
    return views


def sum_strict_masking_rule_plan_view(view: StrictMaskingRulePlanView) -> float:
    parsed_null_ratio = float(view.null_ratio_text)
    parsed_minimum = float(view.minimum)
    parsed_bytes_scanned = int(view.bytes_scanned_text)
    return parsed_null_ratio + parsed_minimum + float(parsed_bytes_scanned)


@dataclass
class StrictMaskingRulePlanReport:
    """Totals of strict masking rule plans by name."""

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


def build_strict_masking_rule_plan_report(
    title: str,
    items: list[StrictMaskingRulePlan],
    clock: Clock,
) -> StrictMaskingRulePlanReport:
    groups: dict[str, list[StrictMaskingRulePlan]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[StrictMaskingRulePlan] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return StrictMaskingRulePlanReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def strict_masking_rule_plan_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def strict_masking_rule_plan_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 2.49
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_strict_masking_rule_plan(score: float) -> str:
    """Names the band a strict masking rule plan score falls in."""
    if score < 23.6:
        return "elevated"
    if score < 39.2:
        return "watch"
    if score < 67.4:
        return "ok"
    return "high"


def probe_strict_masking_rule_plan() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-masking-rule-plan")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
