"""Rolling mapping tiers: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.ingestion.throttle.claim.default_throttle_ledger import DefaultThrottleLedger
from acme_data.domains.ingestion.throttle.claim.throttle_proposal import normalize_throttle_proposal_code
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RollingMappingTierStatus(StrEnum):
    """Where a rolling mapping tier is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class RollingMappingTier:
    """The record of a rolling mapping tier and its current status."""

    code: str
    name: str
    starts_at: int
    external_ref: str
    updated_at: int
    weight: float
    sequence: int
    contact_email: str
    watermark: int
    status: RollingMappingTierStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RollingMappingTierStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: RollingMappingTierStatus) -> bool:
        match self.status:
            case RollingMappingTierStatus.DRAFT:
                match next_:
                    case RollingMappingTierStatus.PENDING | RollingMappingTierStatus.CLOSED:
                        return True
                return False
            case RollingMappingTierStatus.PENDING:
                match next_:
                    case RollingMappingTierStatus.SUSPENDED | RollingMappingTierStatus.CLOSED:
                        return True
                return False
            case RollingMappingTierStatus.ACTIVE:
                match next_:
                    case RollingMappingTierStatus.SUSPENDED | RollingMappingTierStatus.CLOSED:
                        return True
                return False
            case RollingMappingTierStatus.SUSPENDED:
                match next_:
                    case RollingMappingTierStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: RollingMappingTierStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"rolling mapping tier {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} [{self.name}]"

    def projected_volume(self) -> float:
        return round(float(self.starts_at) - float(self.watermark), 2)

    def copy(self) -> RollingMappingTier:
        return RollingMappingTier(
            code=self.code,
            name=self.name,
            starts_at=self.starts_at,
            external_ref=self.external_ref,
            updated_at=self.updated_at,
            weight=self.weight,
            sequence=self.sequence,
            contact_email=self.contact_email,
            watermark=self.watermark,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_rolling_mapping_tier(code: str, name: str) -> RollingMappingTier:
    """Starts a rolling mapping tier in status draft."""
    return RollingMappingTier(
        code=code,
        name=name,
        starts_at=0,
        external_ref="",
        updated_at=0,
        weight=0.0,
        sequence=0,
        contact_email="",
        watermark=0,
        status=RollingMappingTierStatus.DRAFT,
    )


class RollingMappingTierRule(Protocol):
    """A rule a rolling mapping tier must pass. Check returns its problems, or none."""

    def check(self, item: RollingMappingTier) -> list[str]: ...


@dataclass
class RollingMappingTierSequenceRangeRule:
    min: int
    max: int

    def check(self, item: RollingMappingTier) -> list[str]:
        value = item.sequence
        if value < self.min or value > self.max:
            return [f"sequence {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class RollingMappingTierExternalRefLengthRule:
    max_length: int

    def check(self, item: RollingMappingTier) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMappingTierNameLengthRule:
    max_length: int

    def check(self, item: RollingMappingTier) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMappingTierCodeLengthRule:
    max_length: int

    def check(self, item: RollingMappingTier) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMappingTierContactEmailLengthRule:
    max_length: int

    def check(self, item: RollingMappingTier) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RollingMappingTierRequiredCodeRule:
    message: str

    def check(self, item: RollingMappingTier) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RollingMappingTierValidator:
    """Runs every rule of a rolling mapping tier."""

    rules: list[RollingMappingTierRule]

    def validate(self, item: RollingMappingTier) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RollingMappingTier) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RollingMappingTier]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_rolling_mapping_tier_validator() -> RollingMappingTierValidator:
    return RollingMappingTierValidator(
        rules=[RollingMappingTierSequenceRangeRule(min=32, max=1000), RollingMappingTierExternalRefLengthRule(max_length=16), RollingMappingTierNameLengthRule(max_length=80), RollingMappingTierCodeLengthRule(max_length=1000), RollingMappingTierContactEmailLengthRule(max_length=80), RollingMappingTierRequiredCodeRule(message="rolling mapping tier needs a value")],
    )


class RollingMappingTierStep(Protocol):
    """One step of the rolling mapping tier calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RollingMappingTier, value: float) -> float: ...


@dataclass
class NameRollingMappingTierAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: RollingMappingTier, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredRollingMappingTierAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RollingMappingTier, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumRollingMappingTierAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RollingMappingTier, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapRollingMappingTierAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RollingMappingTier, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RollingMappingTierEngine:
    """Runs the rolling mapping tier steps in order and keeps a trace of each."""

    steps: list[RollingMappingTierStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: RollingMappingTier) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[RollingMappingTier]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_rolling_mapping_tier_engine() -> RollingMappingTierEngine:
    return RollingMappingTierEngine(
        steps=[NameRollingMappingTierAdjuster(factors={"online": 0.81, "north": 1.16, "south": 0.88}), TieredRollingMappingTierAdjuster(bounds=[643.0, 7955.0], rates=[0.88, 0.91]), MinimumRollingMappingTierAdjuster(minimum=10.1), CapRollingMappingTierAdjuster(cap=11902.0)],
        trace=[],
        floor=2.9,
        ceiling=56880.0,
    )


@dataclass
class RollingMappingTierView:
    """How screens and exports show a rolling mapping tier."""

    code: str
    name_text: str
    starts_at: str
    external_ref: str
    updated_at: str
    weight: str
    sequence: str
    contact_email: str
    watermark: str
    status_label: str


def to_rolling_mapping_tier_view(item: RollingMappingTier) -> RollingMappingTierView:
    return RollingMappingTierView(
        code=item.code,
        name_text=item.name,
        starts_at=str(item.starts_at),
        external_ref=item.external_ref,
        updated_at=str(item.updated_at),
        weight=format(item.weight, ".2f"),
        sequence=str(item.sequence),
        contact_email=item.contact_email,
        watermark=str(item.watermark),
        status_label=f"{item.status}".upper(),
    )


def to_rolling_mapping_tier_views(items: list[RollingMappingTier]) -> list[RollingMappingTierView]:
    views: list[RollingMappingTierView] = []
    for item in items:
        views.append(to_rolling_mapping_tier_view(item))
    return views


def sum_rolling_mapping_tier_view(view: RollingMappingTierView) -> float:
    parsed_starts_at = int(view.starts_at)
    parsed_updated_at = int(view.updated_at)
    parsed_weight = float(view.weight)
    return float(parsed_starts_at) + float(parsed_updated_at) + parsed_weight


@dataclass
class RollingMappingTierReport:
    """Totals of rolling mapping tiers by name."""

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


def build_rolling_mapping_tier_report(
    title: str,
    items: list[RollingMappingTier],
    clock: Clock,
) -> RollingMappingTierReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.projected_volume()
        counts[key] = counts.get(key, 0) + 1
    return RollingMappingTierReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_rolling_mapping_tier_code(code: str) -> str:
    """Puts a rolling mapping tier code in its canonical RMT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RMT-"):
        return clean
    return f"RMT-{clean.replace(' ', '-')}"


def rolling_mapping_tier_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 12348.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 12348.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_default_throttle_ledgers_for_tier(items: list[DefaultThrottleLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.measured_value()
    return totals


def derive_rolling_mapping_tiers_from_ledger(items: list[DefaultThrottleLedger]) -> list[RollingMappingTier]:
    out: list[RollingMappingTier] = []
    for item in items:
        derived = new_rolling_mapping_tier(item.code + "-draft", item.label())
        out.append(derived)
    return out


def settle_rolling_mapping_tier(item: RollingMappingTier) -> str:
    return normalize_throttle_proposal_code(item.code)
