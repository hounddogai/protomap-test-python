"""Budget audits: the record, its validation rules, calculation, views, policies, and what it derives from other
records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.rollup.manual_storage_tier_rollup import (
    ManualStorageTierRollup,
    normalize_manual_storage_tier_rollup_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize


class BudgetAuditStatus(StrEnum):
    """Where a budget audit is in its life cycle."""

    OPEN = "open"
    IN_REVIEW = "in_review"
    RESOLVED = "resolved"
    REOPENED = "reopened"
    ARCHIVED = "archived"


@dataclass
class BudgetAudit:
    """One budget audit, with what the planners need to act on it."""

    code: str
    name: str
    sample_rate: float
    weight: float
    owner_team: str
    tags: list[str]
    rate: float
    approved: bool
    limit: int
    starts_at: int
    status: BudgetAuditStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BudgetAuditStatus.ARCHIVED:
                return True
        return False

    def can_move_to(self, next_: BudgetAuditStatus) -> bool:
        match self.status:
            case BudgetAuditStatus.OPEN:
                return next_ == BudgetAuditStatus.IN_REVIEW or next_ == BudgetAuditStatus.REOPENED
            case BudgetAuditStatus.IN_REVIEW:
                return next_ == BudgetAuditStatus.REOPENED
            case BudgetAuditStatus.RESOLVED:
                return next_ == BudgetAuditStatus.ARCHIVED
            case BudgetAuditStatus.REOPENED:
                return next_ == BudgetAuditStatus.ARCHIVED
        return False

    def move_to(self, next_: BudgetAuditStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"budget audit {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def has_tag(self, tag: str) -> bool:
        for candidate in self.tags:
            if normalize(candidate) == normalize(tag):
                return True
        return False

    def effective_load(self) -> float:
        return round(self.rate + float(self.starts_at), 2)

    def copy(self) -> BudgetAudit:
        return BudgetAudit(
            code=self.code,
            name=self.name,
            sample_rate=self.sample_rate,
            weight=self.weight,
            owner_team=self.owner_team,
            tags=self.tags,
            rate=self.rate,
            approved=self.approved,
            limit=self.limit,
            starts_at=self.starts_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.owner_team)


def new_budget_audit(code: str, name: str) -> BudgetAudit:
    """Starts a budget audit in status open."""
    return BudgetAudit(
        code=code,
        name=name,
        sample_rate=0.0,
        weight=0.0,
        owner_team="",
        tags=[],
        rate=0.0,
        approved=False,
        limit=0,
        starts_at=0,
        status=BudgetAuditStatus.OPEN,
    )


class BudgetAuditRule(Protocol):
    """A rule a budget audit must pass. Check returns its problems, or none."""

    def check(self, item: BudgetAudit) -> list[str]: ...


@dataclass
class BudgetAuditRateRangeRule:
    min: float
    max: float

    def check(self, item: BudgetAudit) -> list[str]:
        value = item.rate
        problems: list[str] = []
        if value < self.min:
            problems.append(f"rate {value} is below {self.min}")
        if value > self.max:
            problems.append(f"rate {value} is above {self.max}")
        return problems


@dataclass
class BudgetAuditTagsLimitRule:
    max_count: int
    banned: list[str]

    def check(self, item: BudgetAudit) -> list[str]:
        problems: list[str] = []
        if len(item.tags) > self.max_count:
            problems.append(f"has {len(item.tags)} tags, at most {self.max_count} allowed")
        for tag in item.tags:
            if tag in self.banned:
                problems.append(f"tag {tag} is not allowed")
        return problems


@dataclass
class BudgetAuditApprovedGuardRule:
    limit: float

    def check(self, item: BudgetAudit) -> list[str]:
        if item.approved and item.sample_rate > self.limit:
            return [f"sample rate {item.sample_rate} exceeds {self.limit} while approved"]
        return []


@dataclass
class BudgetAuditLimitRangeRule:
    min: int
    max: int

    def check(self, item: BudgetAudit) -> list[str]:
        value = item.limit
        problems: list[str] = []
        if value < self.min:
            problems.append(f"limit {value} is below {self.min}")
        if value > self.max:
            problems.append(f"limit {value} is above {self.max}")
        return problems


@dataclass
class BudgetAuditRequiredNameRule:
    message: str

    def check(self, item: BudgetAudit) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetAuditRequiredCodeRule:
    message: str

    def check(self, item: BudgetAudit) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BudgetAuditValidator:
    """Runs every rule of a budget audit."""

    rules: list[BudgetAuditRule]

    def validate(self, item: BudgetAudit) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BudgetAudit) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BudgetAudit]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_budget_audit_validator() -> BudgetAuditValidator:
    return BudgetAuditValidator(
        rules=[BudgetAuditRateRangeRule(min=6.6, max=2899.4), BudgetAuditTagsLimitRule(max_count=1000, banned=["seasonal", "default", "manual"]), BudgetAuditApprovedGuardRule(limit=2.7), BudgetAuditLimitRangeRule(min=32, max=1000), BudgetAuditRequiredNameRule(message="budget audit needs a value"), BudgetAuditRequiredCodeRule(message="budget audit needs this field")],
    )


class BudgetAuditAdjuster(Protocol):
    """One step of the budget audit calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BudgetAudit, value: float) -> float: ...


@dataclass
class MinimumBudgetAuditAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BudgetAudit, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedBudgetAuditAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BudgetAudit, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BudgetAuditSampleRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus sample rate times {self.weight}"

    def adjust(self, item: BudgetAudit, value: float) -> float:
        return value + item.sample_rate * self.weight


@dataclass
class CapBudgetAuditAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BudgetAudit, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BudgetAuditEngine:
    """Runs the budget audit steps in order and keeps a trace of each."""

    steps: list[BudgetAuditAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BudgetAudit) -> float:
        current = item.effective_load()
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

    def evaluate_all(self, items: list[BudgetAudit]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_budget_audit_engine(flags: Registry) -> BudgetAuditEngine:
    return BudgetAuditEngine(
        steps=[MinimumBudgetAuditAdjuster(minimum=17.3), FlaggedBudgetAuditAdjuster(flags=flags, flag="budget-audit-regional", percent=5.0), BudgetAuditSampleRateOffsetAdjuster(weight=0.94), CapBudgetAuditAdjuster(cap=4427.0)],
        trace=[],
        floor=4.2,
        ceiling=98179.7,
    )


@dataclass
class BudgetAuditView:
    """How screens and exports show a budget audit."""

    code: str
    name_text: str
    sample_rate: str
    weight: str
    owner_team: str
    rate: str
    approved: str
    limit: str
    starts_at_text: str
    status_label: str


def to_budget_audit_view(item: BudgetAudit) -> BudgetAuditView:
    return BudgetAuditView(
        code=item.code,
        name_text=item.name,
        sample_rate=format(item.sample_rate, ".2f"),
        weight=format(item.weight, ".2f"),
        owner_team=item.owner_team,
        rate=format(item.rate, ".2f"),
        approved=f"{item.approved}",
        limit=str(item.limit),
        starts_at_text=str(item.starts_at),
        status_label=f"{item.status}".upper(),
    )


def to_budget_audit_views(items: list[BudgetAudit]) -> list[BudgetAuditView]:
    views: list[BudgetAuditView] = []
    for item in items:
        views.append(to_budget_audit_view(item))
    return views


def sum_budget_audit_view(view: BudgetAuditView) -> float:
    parsed_sample_rate = float(view.sample_rate)
    parsed_weight = float(view.weight)
    parsed_rate = float(view.rate)
    return parsed_sample_rate + parsed_weight + parsed_rate


def budget_audit_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def budget_audit_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 3600


def merge_budget_audit_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def probe_budget_audit() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("budget-audit")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_manual_storage_tier_rollups_for_audit(items: list[ManualStorageTierRollup]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_load()
    return totals


def derive_budget_audits_from_rollup(items: list[ManualStorageTierRollup]) -> list[BudgetAudit]:
    out: list[BudgetAudit] = []
    for item in items:
        derived = new_budget_audit(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_budget_audit(item: BudgetAudit) -> str:
    return normalize_manual_storage_tier_rollup_code(item.code)
