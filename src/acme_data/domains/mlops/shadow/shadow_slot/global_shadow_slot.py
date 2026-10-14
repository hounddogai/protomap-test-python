"""Global shadow slots: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.rollback.digest.capped_rollback_digest import (
    CappedRollbackDigest,
    normalize_capped_rollback_digest_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalShadowSlotStatus(StrEnum):
    """Where a global shadow slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class GlobalShadowSlot:
    """The record of a global shadow slot and its current status."""

    code: str
    name: str
    contact_email: str
    updated_at: int
    unit: str
    row_count: int
    phone: str
    freshness_hours: int
    column: str
    expires_at: int
    cost: float
    status: GlobalShadowSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalShadowSlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: GlobalShadowSlotStatus) -> bool:
        match self.status:
            case GlobalShadowSlotStatus.PLANNED:
                match next_:
                    case GlobalShadowSlotStatus.IN_PROGRESS:
                        return True
                return False
            case GlobalShadowSlotStatus.SCHEDULED:
                return next_ == GlobalShadowSlotStatus.CANCELLED
            case GlobalShadowSlotStatus.IN_PROGRESS:
                match next_:
                    case GlobalShadowSlotStatus.CANCELLED:
                        return True
                return False
            case GlobalShadowSlotStatus.COMPLETED:
                match next_:
                    case GlobalShadowSlotStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalShadowSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global shadow slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def effective_load(self) -> float:
        return round(float(self.expires_at) * float(self.updated_at), 2)

    def copy(self) -> GlobalShadowSlot:
        return GlobalShadowSlot(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            updated_at=self.updated_at,
            unit=self.unit,
            row_count=self.row_count,
            phone=self.phone,
            freshness_hours=self.freshness_hours,
            column=self.column,
            expires_at=self.expires_at,
            cost=self.cost,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_global_shadow_slot(code: str, name: str) -> GlobalShadowSlot:
    """Starts a global shadow slot in status planned."""
    return GlobalShadowSlot(
        code=code,
        name=name,
        contact_email="",
        updated_at=0,
        unit="",
        row_count=0,
        phone="",
        freshness_hours=0,
        column="",
        expires_at=0,
        cost=0.0,
        status=GlobalShadowSlotStatus.PLANNED,
    )


class GlobalShadowSlotRule(Protocol):
    """A rule a global shadow slot must pass. Check returns its problems, or none."""

    def check(self, item: GlobalShadowSlot) -> list[str]: ...


@dataclass
class GlobalShadowSlotCodeLengthRule:
    max_length: int

    def check(self, item: GlobalShadowSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalShadowSlotRequiredCodeRule:
    message: str

    def check(self, item: GlobalShadowSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalShadowSlotContactEmailLengthRule:
    max_length: int

    def check(self, item: GlobalShadowSlot) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalShadowSlotAllowedColumnRule:
    allowed: list[str]

    def check(self, item: GlobalShadowSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.column) in self.allowed:
            return [f"column {item.column} is duplicated"]
        return []


@dataclass
class GlobalShadowSlotExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalShadowSlot) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class GlobalShadowSlotUnitLengthRule:
    max_length: int

    def check(self, item: GlobalShadowSlot) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalShadowSlotValidator:
    """Runs every rule of a global shadow slot."""

    rules: list[GlobalShadowSlotRule]

    def validate(self, item: GlobalShadowSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: GlobalShadowSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalShadowSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_shadow_slot_validator() -> GlobalShadowSlotValidator:
    return GlobalShadowSlotValidator(
        rules=[GlobalShadowSlotCodeLengthRule(max_length=32), GlobalShadowSlotRequiredCodeRule(message="global shadow slot needs a value"), GlobalShadowSlotContactEmailLengthRule(max_length=255), GlobalShadowSlotAllowedColumnRule(allowed=[]), GlobalShadowSlotExpiresAtRangeRule(min=80, max=255), GlobalShadowSlotUnitLengthRule(max_length=32)],
    )


class GlobalShadowSlotFactor(Protocol):
    """One step of the global shadow slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalShadowSlot, value: float) -> float: ...


@dataclass
class TieredGlobalShadowSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalShadowSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingGlobalShadowSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalShadowSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumGlobalShadowSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: GlobalShadowSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedGlobalShadowSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalShadowSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class GlobalShadowSlotEngine:
    """Runs the global shadow slot steps in order and keeps a trace of each."""

    steps: list[GlobalShadowSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: GlobalShadowSlot) -> float:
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

    def evaluate_all(self, items: list[GlobalShadowSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_global_shadow_slot_engine(flags: Registry) -> GlobalShadowSlotEngine:
    return GlobalShadowSlotEngine(
        steps=[TieredGlobalShadowSlotAdjuster(bounds=[501.0, 1886.0, 8829.0], rates=[1.02, 1.17, 1.04]), RoundingGlobalShadowSlotAdjuster(step=0.1), MinimumGlobalShadowSlotAdjuster(minimum=45.0), FlaggedGlobalShadowSlotAdjuster(flags=flags, flag="global-shadow-slot-legacy", percent=-5.6)],
        trace=[],
        floor=0.5,
        ceiling=97586.0,
    )


@dataclass
class GlobalShadowSlotReport:
    """Totals of global shadow slots by unit."""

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


def build_global_shadow_slot_report(
    title: str,
    items: list[GlobalShadowSlot],
    clock: Clock,
) -> GlobalShadowSlotReport:
    groups: dict[str, list[GlobalShadowSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalShadowSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.effective_load()), 2)
        counts[key] = len(members)
    return GlobalShadowSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_global_shadow_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-shadow-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_global_shadow_slot_code(code: str) -> str:
    """Puts a global shadow slot code in its canonical GSS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("GSS-"):
        return clean
    return f"GSS-{clean.replace(' ', '-')}"


def global_shadow_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 56465.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 56465.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_capped_rollback_digests_for_slot(items: list[CappedRollbackDigest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_exposure()
    return totals


def derive_global_shadow_slots_from_digest(items: list[CappedRollbackDigest]) -> list[GlobalShadowSlot]:
    out: list[GlobalShadowSlot] = []
    for item in items:
        derived = new_global_shadow_slot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def normalize_global_shadow_slot(item: GlobalShadowSlot) -> str:
    return normalize_capped_rollback_digest_code(item.code)
