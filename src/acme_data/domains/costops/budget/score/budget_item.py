"""Budget items: the record, its validation rules, policies, and what it derives from other records."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.budget.agreement.budget_batch import normalize_budget_batch_code
from acme_data.domains.costops.budget.agreement.tiered_budget_claim import TieredBudgetClaim
from acme_data.domains.costops.chargeback.policy.chargeback_policy import ChargebackPolicy
from acme_data.domains.costops.chargeback.policy.global_chargeback_exception import (
    classify_global_chargeback_exception,
)
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BudgetItemStatus(StrEnum):
    """Where a budget item is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class BudgetItem:
    """A budget item as the budget team keeps it."""

    code: str
    label: str
    priority: int
    timezone: str
    pinned: bool
    country: str
    sample_rate: float
    minimum: float
    tags: list[str]
    summary: str
    locale: str
    status: BudgetItemStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetItemStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: BudgetItemStatus) -> bool:
        match self.status:
            case BudgetItemStatus.REQUESTED:
                return next_ == BudgetItemStatus.REVOKED or next_ == BudgetItemStatus.EXPIRED
            case BudgetItemStatus.GRANTED:
                return next_ == BudgetItemStatus.REVOKED
            case BudgetItemStatus.REVOKED:
                match next_:
                    case BudgetItemStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: BudgetItemStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget item {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def projected_volume(self) -> float:
        return round(self.minimum + float(self.priority), 2)

    def copy(self) -> BudgetItem:
        return BudgetItem(
            code=self.code,
            label=self.label,
            priority=self.priority,
            timezone=self.timezone,
            pinned=self.pinned,
            country=self.country,
            sample_rate=self.sample_rate,
            minimum=self.minimum,
            tags=self.tags,
            summary=self.summary,
            locale=self.locale,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_budget_item(code: str, label: str) -> BudgetItem:
    """Starts a budget item in status requested."""
    return BudgetItem(
        code=code,
        label=label,
        priority=0,
        timezone="",
        pinned=False,
        country="",
        sample_rate=0.0,
        minimum=0.0,
        tags=[],
        summary="",
        locale="",
        status=BudgetItemStatus.REQUESTED,
    )


class BudgetItemRule(Protocol):
    """A rule a budget item must pass. Check returns its problems, or none."""

    def check(self, item: BudgetItem) -> list[str]: ...


@dataclass
class BudgetItemRequiredCodeRule:
    message: str

    def check(self, item: BudgetItem) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetItemCodePrefixRule:
    prefix: str

    def check(self, item: BudgetItem) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BudgetItemCodeLengthRule:
    max_length: int

    def check(self, item: BudgetItem) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BudgetItemPriorityRangeRule:
    min: int
    max: int

    def check(self, item: BudgetItem) -> list[str]:
        value = item.priority
        problems: list[str] = []
        if value < self.min:
            problems.append(f"priority {value} is below {self.min}")
        if value > self.max:
            problems.append(f"priority {value} is above {self.max}")
        return problems


@dataclass
class BudgetItemValidator:
    """Runs every rule of a budget item."""

    rules: list[BudgetItemRule]

    def validate(self, item: BudgetItem) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: BudgetItem) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetItem]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_item_validator() -> BudgetItemValidator:
    return BudgetItemValidator(
        rules=[BudgetItemRequiredCodeRule(message="budget item needs an entry"), BudgetItemCodePrefixRule(prefix="REF"), BudgetItemCodeLengthRule(max_length=32), BudgetItemPriorityRangeRule(min=16, max=3600)],
    )


def budget_item_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400


def classify_budget_item(score: float) -> str:
    """Names the band a budget item score falls in."""
    if score < 37.4:
        return "medium"
    if score < 45.6:
        return "ok"
    if score < 96.8:
        return "minimal"
    return "critical"


def probe_budget_item() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-item")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_chargeback_policies_for_item(items: list[ChargebackPolicy]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_volume()
    return totals


def derive_budget_items_from_policy(items: list[ChargebackPolicy]) -> list[BudgetItem]:
    out: list[BudgetItem] = []
    for item in items:
        derived = new_budget_item(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def resolve_budget_item(item: BudgetItem) -> str:
    return classify_global_chargeback_exception(item.projected_volume())


def summarize_tiered_budget_claims_for_item(items: list[TieredBudgetClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_budget_items_from_claim(items: list[TieredBudgetClaim]) -> list[BudgetItem]:
    out: list[BudgetItem] = []
    for item in items:
        derived = new_budget_item(item.code + "-plan", item.label())
        out.append(derived)
    return out


def allocate_budget_item(item: BudgetItem) -> str:
    return normalize_budget_batch_code(item.code)
