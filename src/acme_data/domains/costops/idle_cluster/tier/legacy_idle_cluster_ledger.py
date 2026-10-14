"""Legacy idle cluster ledgers: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.global_budget_item.global_budget_item import (
    GlobalBudgetItem,
    global_budget_item_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class LegacyIdleClusterLedgerStatus(StrEnum):
    """Where a legacy idle cluster ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class LegacyIdleClusterLedger:
    """A legacy idle cluster ledger. Its code is unique within a tenant."""

    code: str
    name: str
    phone: str
    active: bool
    pinned: bool
    archived: bool
    quantity: int
    status: LegacyIdleClusterLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LegacyIdleClusterLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: LegacyIdleClusterLedgerStatus) -> bool:
        match self.status:
            case LegacyIdleClusterLedgerStatus.DRAFT:
                return next_ == LegacyIdleClusterLedgerStatus.PENDING or next_ == LegacyIdleClusterLedgerStatus.CLOSED
            case LegacyIdleClusterLedgerStatus.PENDING:
                match next_:
                    case LegacyIdleClusterLedgerStatus.ACTIVE | LegacyIdleClusterLedgerStatus.CLOSED:
                        return True
                return False
            case LegacyIdleClusterLedgerStatus.ACTIVE:
                return next_ == LegacyIdleClusterLedgerStatus.SUSPENDED or next_ == LegacyIdleClusterLedgerStatus.CLOSED
            case LegacyIdleClusterLedgerStatus.SUSPENDED:
                match next_:
                    case LegacyIdleClusterLedgerStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: LegacyIdleClusterLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"legacy idle cluster ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> LegacyIdleClusterLedger:
        return LegacyIdleClusterLedger(
            code=self.code,
            name=self.name,
            phone=self.phone,
            active=self.active,
            pinned=self.pinned,
            archived=self.archived,
            quantity=self.quantity,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_legacy_idle_cluster_ledger(code: str, name: str) -> LegacyIdleClusterLedger:
    """Starts a legacy idle cluster ledger in status draft."""
    return LegacyIdleClusterLedger(
        code=code,
        name=name,
        phone="",
        active=False,
        pinned=False,
        archived=False,
        quantity=0,
        status=LegacyIdleClusterLedgerStatus.DRAFT,
    )


class LegacyIdleClusterLedgerRule(Protocol):
    """A rule a legacy idle cluster ledger must pass. Check returns its problems, or none."""

    def check(self, item: LegacyIdleClusterLedger) -> list[str]: ...


@dataclass
class LegacyIdleClusterLedgerRequiredCodeRule:
    message: str

    def check(self, item: LegacyIdleClusterLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LegacyIdleClusterLedgerNameLengthRule:
    max_length: int

    def check(self, item: LegacyIdleClusterLedger) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIdleClusterLedgerActiveGuardRule:
    limit: int

    def check(self, item: LegacyIdleClusterLedger) -> list[str]:
        if item.active and item.quantity > self.limit:
            return [f"quantity {item.quantity} exceeds {self.limit} while active"]
        return []


@dataclass
class LegacyIdleClusterLedgerQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LegacyIdleClusterLedger) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class LegacyIdleClusterLedgerCodeLengthRule:
    max_length: int

    def check(self, item: LegacyIdleClusterLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LegacyIdleClusterLedgerValidator:
    """Runs every rule of a legacy idle cluster ledger."""

    rules: list[LegacyIdleClusterLedgerRule]

    def validate(self, item: LegacyIdleClusterLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: LegacyIdleClusterLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LegacyIdleClusterLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_legacy_idle_cluster_ledger_validator() -> LegacyIdleClusterLedgerValidator:
    return LegacyIdleClusterLedgerValidator(
        rules=[LegacyIdleClusterLedgerRequiredCodeRule(message="legacy idle cluster ledger needs this field"), LegacyIdleClusterLedgerNameLengthRule(max_length=32), LegacyIdleClusterLedgerActiveGuardRule(limit=16), LegacyIdleClusterLedgerQuantityRangeRule(min=32, max=1000), LegacyIdleClusterLedgerCodeLengthRule(max_length=80)],
    )


@dataclass
class LegacyIdleClusterLedgerReport:
    """Totals of legacy idle cluster ledgers by name."""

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


def build_legacy_idle_cluster_ledger_report(
    title: str,
    items: list[LegacyIdleClusterLedger],
    clock: Clock,
) -> LegacyIdleClusterLedgerReport:
    groups: dict[str, list[LegacyIdleClusterLedger]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[LegacyIdleClusterLedger] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return LegacyIdleClusterLedgerReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_legacy_idle_cluster_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def legacy_idle_cluster_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_legacy_idle_cluster_ledger(score: float) -> str:
    """Names the band a legacy idle cluster ledger score falls in."""
    if score < 3.9:
        return "elevated"
    if score < 21.2:
        return "low"
    if score < 23.9:
        return "watch"
    if score < 51.7:
        return "minimal"
    return "high"


def summarize_global_budget_items_for_ledger(items: list[GlobalBudgetItem]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_legacy_idle_cluster_ledgers_from_item(items: list[GlobalBudgetItem]) -> list[LegacyIdleClusterLedger]:
    out: list[LegacyIdleClusterLedger] = []
    for item in items:
        derived = new_legacy_idle_cluster_ledger(item.code + "-next", item.label())
        out.append(derived)
    return out


def estimate_legacy_idle_cluster_ledger(item: LegacyIdleClusterLedger) -> float:
    return global_budget_item_weight(8, True)
