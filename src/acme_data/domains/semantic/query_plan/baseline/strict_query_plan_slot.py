"""Strict query plan slots: the record, its validation rules, reports, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.semantic.view.rule.adaptive_view_budget import (
    AdaptiveViewBudget,
    normalize_adaptive_view_budget_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class StrictQueryPlanSlotStatus(StrEnum):
    """Where a strict query plan slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictQueryPlanSlot:
    """The record of a strict query plan slot and its current status."""

    code: str
    label: str
    locale: str
    window_days: int
    phone: str
    timezone: str
    owner_team: str
    unit: str
    feature_name: str
    status: StrictQueryPlanSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictQueryPlanSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictQueryPlanSlotStatus) -> bool:
        match self.status:
            case StrictQueryPlanSlotStatus.REQUESTED:
                match next_:
                    case StrictQueryPlanSlotStatus.REVOKED | StrictQueryPlanSlotStatus.EXPIRED:
                        return True
                return False
            case StrictQueryPlanSlotStatus.GRANTED:
                match next_:
                    case StrictQueryPlanSlotStatus.EXPIRED:
                        return True
                return False
            case StrictQueryPlanSlotStatus.REVOKED:
                match next_:
                    case StrictQueryPlanSlotStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictQueryPlanSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict query plan slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def measured_value(self) -> float:
        return float(self.window_days)

    def copy(self) -> StrictQueryPlanSlot:
        return StrictQueryPlanSlot(
            code=self.code,
            label=self.label,
            locale=self.locale,
            window_days=self.window_days,
            phone=self.phone,
            timezone=self.timezone,
            owner_team=self.owner_team,
            unit=self.unit,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_strict_query_plan_slot(code: str, label: str) -> StrictQueryPlanSlot:
    """Starts a strict query plan slot in status requested."""
    return StrictQueryPlanSlot(
        code=code,
        label=label,
        locale="",
        window_days=0,
        phone="",
        timezone="",
        owner_team="",
        unit="",
        feature_name="",
        status=StrictQueryPlanSlotStatus.REQUESTED,
    )


class StrictQueryPlanSlotRule(Protocol):
    """A rule a strict query plan slot must pass. Check returns its problems, or none."""

    def check(self, item: StrictQueryPlanSlot) -> list[str]: ...


@dataclass
class StrictQueryPlanSlotRequiredLabelRule:
    message: str

    def check(self, item: StrictQueryPlanSlot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictQueryPlanSlotLocaleLengthRule:
    max_length: int

    def check(self, item: StrictQueryPlanSlot) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictQueryPlanSlotRequiredLocaleRule:
    message: str

    def check(self, item: StrictQueryPlanSlot) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictQueryPlanSlotValidator:
    """Runs every rule of a strict query plan slot."""

    rules: list[StrictQueryPlanSlotRule]

    def validate(self, item: StrictQueryPlanSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictQueryPlanSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictQueryPlanSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_query_plan_slot_validator() -> StrictQueryPlanSlotValidator:
    return StrictQueryPlanSlotValidator(
        rules=[StrictQueryPlanSlotRequiredLabelRule(message="strict query plan slot needs a value"), StrictQueryPlanSlotLocaleLengthRule(max_length=64), StrictQueryPlanSlotRequiredLocaleRule(message="strict query plan slot needs an entry")],
    )


@dataclass
class StrictQueryPlanSlotReport:
    """Totals of strict query plan slots by locale."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["locale", "count", "total", "share"])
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


def build_strict_query_plan_slot_report(
    title: str,
    items: list[StrictQueryPlanSlot],
    clock: Clock,
) -> StrictQueryPlanSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return StrictQueryPlanSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_strict_query_plan_slot_code(code: str) -> str:
    """Puts a strict query plan slot code in its canonical SQPS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SQPS-"):
        return clean
    return f"SQPS-{clean.replace(' ', '-')}"


def probe_strict_query_plan_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-query-plan-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def strict_query_plan_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 10)) * 1.62
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_strict_query_plan_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_adaptive_view_budgets_for_slot(items: list[AdaptiveViewBudget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_total()
    return totals


def derive_strict_query_plan_slots_from_budget(items: list[AdaptiveViewBudget]) -> list[StrictQueryPlanSlot]:
    out: list[StrictQueryPlanSlot] = []
    for item in items:
        derived = new_strict_query_plan_slot(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def compute_strict_query_plan_slot(item: StrictQueryPlanSlot) -> str:
    return normalize_adaptive_view_budget_code(item.code)
