"""Regional warehouse credit slots: the record, its validation rules, calculation, views, reports, policies, and what
it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.storage_tier.tier_profile.default_storage_tier_target import DefaultStorageTierTarget
from acme_data.domains.costops.storage_tier.tier_profile.pending_storage_tier_profile import (
    normalize_pending_storage_tier_profile_code,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class RegionalWarehouseCreditSlotStatus(StrEnum):
    """Where a regional warehouse credit slot is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class RegionalWarehouseCreditSlot:
    """A regional warehouse credit slot as the warehouse credit team keeps it."""

    code: str
    label: str
    freshness_hours: int
    country: str
    category: str
    description: str
    partition: str
    duration_minutes: int
    status: RegionalWarehouseCreditSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RegionalWarehouseCreditSlotStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: RegionalWarehouseCreditSlotStatus) -> bool:
        match self.status:
            case RegionalWarehouseCreditSlotStatus.PROPOSED:
                match next_:
                    case RegionalWarehouseCreditSlotStatus.WITHDRAWN:
                        return True
                return False
            case RegionalWarehouseCreditSlotStatus.APPROVED:
                match next_:
                    case RegionalWarehouseCreditSlotStatus.REJECTED | RegionalWarehouseCreditSlotStatus.WITHDRAWN:
                        return True
                return False
            case RegionalWarehouseCreditSlotStatus.REJECTED:
                return next_ == RegionalWarehouseCreditSlotStatus.WITHDRAWN
        return False

    def move_to(self, next_: RegionalWarehouseCreditSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"regional warehouse credit slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def adjusted_volume(self) -> float:
        return round(float(self.freshness_hours) * float(self.duration_minutes), 2)

    def copy(self) -> RegionalWarehouseCreditSlot:
        return RegionalWarehouseCreditSlot(
            code=self.code,
            label=self.label,
            freshness_hours=self.freshness_hours,
            country=self.country,
            category=self.category,
            description=self.description,
            partition=self.partition,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.country)


def new_regional_warehouse_credit_slot(code: str, label: str) -> RegionalWarehouseCreditSlot:
    """Starts a regional warehouse credit slot in status proposed."""
    return RegionalWarehouseCreditSlot(
        code=code,
        label=label,
        freshness_hours=0,
        country="",
        category="",
        description="",
        partition="",
        duration_minutes=0,
        status=RegionalWarehouseCreditSlotStatus.PROPOSED,
    )


class RegionalWarehouseCreditSlotRule(Protocol):
    """A rule a regional warehouse credit slot must pass. Check returns its problems, or none."""

    def check(self, item: RegionalWarehouseCreditSlot) -> list[str]: ...


@dataclass
class RegionalWarehouseCreditSlotCodeLengthRule:
    max_length: int

    def check(self, item: RegionalWarehouseCreditSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalWarehouseCreditSlotRequiredCodeRule:
    message: str

    def check(self, item: RegionalWarehouseCreditSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalWarehouseCreditSlotDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: RegionalWarehouseCreditSlot) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class RegionalWarehouseCreditSlotCountryLengthRule:
    max_length: int

    def check(self, item: RegionalWarehouseCreditSlot) -> list[str]:
        size = len(item.country)
        if size > self.max_length:
            return [f"country is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RegionalWarehouseCreditSlotRequiredCategoryRule:
    message: str

    def check(self, item: RegionalWarehouseCreditSlot) -> list[str]:
        if item.category.strip() == "":
            return [self.message]
        return []


@dataclass
class RegionalWarehouseCreditSlotValidator:
    """Runs every rule of a regional warehouse credit slot."""

    rules: list[RegionalWarehouseCreditSlotRule]

    def validate(self, item: RegionalWarehouseCreditSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: RegionalWarehouseCreditSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RegionalWarehouseCreditSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_regional_warehouse_credit_slot_validator() -> RegionalWarehouseCreditSlotValidator:
    return RegionalWarehouseCreditSlotValidator(
        rules=[RegionalWarehouseCreditSlotCodeLengthRule(max_length=1000), RegionalWarehouseCreditSlotRequiredCodeRule(message="regional warehouse credit slot needs an entry"), RegionalWarehouseCreditSlotDurationMinutesRangeRule(min=32, max=255), RegionalWarehouseCreditSlotCountryLengthRule(max_length=86400), RegionalWarehouseCreditSlotRequiredCategoryRule(message="regional warehouse credit slot needs an entry")],
    )


class RegionalWarehouseCreditSlotModifier(Protocol):
    """One step of the regional warehouse credit slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RegionalWarehouseCreditSlot, value: float) -> float: ...


@dataclass
class MinimumRegionalWarehouseCreditSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RegionalWarehouseCreditSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredRegionalWarehouseCreditSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: RegionalWarehouseCreditSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CountryRegionalWarehouseCreditSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by country"

    def adjust(self, item: RegionalWarehouseCreditSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapRegionalWarehouseCreditSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: RegionalWarehouseCreditSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedRegionalWarehouseCreditSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RegionalWarehouseCreditSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RegionalWarehouseCreditSlotFreshnessHoursOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus freshness hours times {self.weight}"

    def adjust(self, item: RegionalWarehouseCreditSlot, value: float) -> float:
        return value + float(item.freshness_hours) * self.weight


@dataclass
class RegionalWarehouseCreditSlotEngine:
    """Runs the regional warehouse credit slot steps in order and keeps a trace of each."""

    steps: list[RegionalWarehouseCreditSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: RegionalWarehouseCreditSlot) -> float:
        current = item.adjusted_volume()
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

    def evaluate_all(self, items: list[RegionalWarehouseCreditSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_regional_warehouse_credit_slot_engine(flags: Registry) -> RegionalWarehouseCreditSlotEngine:
    return RegionalWarehouseCreditSlotEngine(
        steps=[MinimumRegionalWarehouseCreditSlotAdjuster(minimum=36.5), TieredRegionalWarehouseCreditSlotAdjuster(bounds=[2322.0, 9601.0], rates=[1.19, 0.9]), CountryRegionalWarehouseCreditSlotAdjuster(factors={"south": 1.28, "north": 1.11}), CapRegionalWarehouseCreditSlotAdjuster(cap=49543.0), FlaggedRegionalWarehouseCreditSlotAdjuster(flags=flags, flag="regional-warehouse-credit-slot-global", percent=-7.7), RegionalWarehouseCreditSlotFreshnessHoursOffsetAdjuster(weight=1.29)],
        trace=[],
        floor=2.5,
        ceiling=58912.0,
    )


@dataclass
class RegionalWarehouseCreditSlotView:
    """How screens and exports show a regional warehouse credit slot."""

    code_text: str
    label_text: str
    freshness_hours: str
    country: str
    category: str
    description: str
    partition: str
    duration_minutes_text: str
    status_label: str


def to_regional_warehouse_credit_slot_view(item: RegionalWarehouseCreditSlot) -> RegionalWarehouseCreditSlotView:
    return RegionalWarehouseCreditSlotView(
        code_text=item.code,
        label_text=item.label,
        freshness_hours=str(item.freshness_hours),
        country=item.country,
        category=item.category,
        description=item.description,
        partition=item.partition,
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_regional_warehouse_credit_slot_views(
    items: list[RegionalWarehouseCreditSlot],
) -> list[RegionalWarehouseCreditSlotView]:
    views: list[RegionalWarehouseCreditSlotView] = []
    for item in items:
        views.append(to_regional_warehouse_credit_slot_view(item))
    return views


def sum_regional_warehouse_credit_slot_view(view: RegionalWarehouseCreditSlotView) -> float:
    parsed_freshness_hours = int(view.freshness_hours)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_freshness_hours) + float(parsed_duration_minutes)


@dataclass
class RegionalWarehouseCreditSlotReport:
    """Totals of regional warehouse credit slots by country."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["country", "count", "total", "share"])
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


def build_regional_warehouse_credit_slot_report(
    title: str,
    items: list[RegionalWarehouseCreditSlot],
    clock: Clock,
) -> RegionalWarehouseCreditSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_volume()
        counts[key] = counts.get(key, 0) + 1
    return RegionalWarehouseCreditSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def regional_warehouse_credit_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 60


def regional_warehouse_credit_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 85299.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 85299.0:
            break
        spent += amount
        accepted += 1
    return accepted


def probe_regional_warehouse_credit_slot() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("regional-warehouse-credit-slot")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_default_storage_tier_targets_for_slot(items: list[DefaultStorageTierTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_exposure()
    return totals


def derive_regional_warehouse_credit_slots_from_target(
    items: list[DefaultStorageTierTarget],
) -> list[RegionalWarehouseCreditSlot]:
    out: list[RegionalWarehouseCreditSlot] = []
    for item in items:
        derived = new_regional_warehouse_credit_slot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def apply_regional_warehouse_credit_slot(item: RegionalWarehouseCreditSlot) -> str:
    return normalize_pending_storage_tier_profile_code(item.code)
