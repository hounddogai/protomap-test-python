"""Profile slots: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ProfileSlotStatus(StrEnum):
    """Where a profile slot is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class ProfileSlot:
    """A profile slot as the profile team keeps it."""

    code: str
    label: str
    weight: float
    quantity: int
    drift: float
    notes: str
    retries: int
    updated_at: int
    approved: bool
    external_ref: str
    currency: str
    status: ProfileSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ProfileSlotStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: ProfileSlotStatus) -> bool:
        match self.status:
            case ProfileSlotStatus.CREATED:
                match next_:
                    case ProfileSlotStatus.PUBLISHED | ProfileSlotStatus.RETIRED:
                        return True
                return False
            case ProfileSlotStatus.VALIDATED:
                return next_ == ProfileSlotStatus.PUBLISHED or next_ == ProfileSlotStatus.RETIRED
            case ProfileSlotStatus.PUBLISHED:
                return next_ == ProfileSlotStatus.RETIRED
        return False

    def move_to(self, next_: ProfileSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"profile slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.updated_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.label}"

    def weighted_volume(self) -> float:
        return round(float(self.updated_at) + float(self.quantity), 2)

    def copy(self) -> ProfileSlot:
        return ProfileSlot(
            code=self.code,
            label=self.label,
            weight=self.weight,
            quantity=self.quantity,
            drift=self.drift,
            notes=self.notes,
            retries=self.retries,
            updated_at=self.updated_at,
            approved=self.approved,
            external_ref=self.external_ref,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_profile_slot(code: str, label: str) -> ProfileSlot:
    """Starts a profile slot in status created."""
    return ProfileSlot(
        code=code,
        label=label,
        weight=0.0,
        quantity=0,
        drift=0.0,
        notes="",
        retries=0,
        updated_at=0,
        approved=False,
        external_ref="",
        currency="",
        status=ProfileSlotStatus.CREATED,
    )


class ProfileSlotRule(Protocol):
    """A rule a profile slot must pass. Check returns its problems, or none."""

    def check(self, item: ProfileSlot) -> list[str]: ...


@dataclass
class ProfileSlotQuantityRangeRule:
    min: int
    max: int

    def check(self, item: ProfileSlot) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class ProfileSlotRequiredCodeRule:
    message: str

    def check(self, item: ProfileSlot) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class ProfileSlotCodeLengthRule:
    max_length: int

    def check(self, item: ProfileSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ProfileSlotValidator:
    """Runs every rule of a profile slot."""

    rules: list[ProfileSlotRule]

    def validate(self, item: ProfileSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ProfileSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ProfileSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_profile_slot_validator() -> ProfileSlotValidator:
    return ProfileSlotValidator(
        rules=[ProfileSlotQuantityRangeRule(min=120, max=255), ProfileSlotRequiredCodeRule(message="profile slot needs an entry"), ProfileSlotCodeLengthRule(max_length=16)],
    )


class ProfileSlotStep(Protocol):
    """One step of the profile slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ProfileSlot, value: float) -> float: ...


@dataclass
class MinimumProfileSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ProfileSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FlaggedProfileSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ProfileSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ProfileSlotDriftOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus drift times {self.weight}"

    def adjust(self, item: ProfileSlot, value: float) -> float:
        return value + item.drift * self.weight


@dataclass
class LabelProfileSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ProfileSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredProfileSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ProfileSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentProfileSlotAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ProfileSlot, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ProfileSlotEngine:
    """Runs the profile slot steps in order and keeps a trace of each."""

    steps: list[ProfileSlotStep]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ProfileSlot) -> float:
        current = item.weighted_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ProfileSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_profile_slot_engine(flags: Registry) -> ProfileSlotEngine:
    return ProfileSlotEngine(
        steps=[MinimumProfileSlotAdjuster(minimum=39.8), FlaggedProfileSlotAdjuster(flags=flags, flag="profile-slot-fallback", percent=3.9), ProfileSlotDriftOffsetAdjuster(weight=1.17), LabelProfileSlotAdjuster(factors={"west": 0.82, "south": 0.87}), TieredProfileSlotAdjuster(bounds=[2718.0, 3977.0], rates=[1.03, 0.99]), PercentProfileSlotAdjuster(percent=12.1)],
        trace=[],
        floor=1.3,
        ceiling=15404.5,
    )


@dataclass
class ProfileSlotView:
    """How screens and exports show a profile slot."""

    code: str
    label: str
    weight: str
    quantity: str
    drift: str
    notes: str
    retries: str
    updated_at: str
    approved: str
    external_ref: str
    currency: str
    status_label: str


def to_profile_slot_view(item: ProfileSlot) -> ProfileSlotView:
    return ProfileSlotView(
        code=truncate(item.code, 80),
        label=item.label,
        weight=format(item.weight, ".2f"),
        quantity=str(item.quantity),
        drift=format(item.drift, ".2f"),
        notes=item.notes,
        retries=str(item.retries),
        updated_at=str(item.updated_at),
        approved=f"{item.approved}",
        external_ref=item.external_ref,
        currency=truncate(item.currency, 120),
        status_label=f"{item.status}".upper(),
    )


def to_profile_slot_views(items: list[ProfileSlot]) -> list[ProfileSlotView]:
    views: list[ProfileSlotView] = []
    for item in items:
        views.append(to_profile_slot_view(item))
    return views


def sum_profile_slot_view(view: ProfileSlotView) -> float:
    parsed_weight = float(view.weight)
    parsed_quantity = int(view.quantity)
    parsed_drift = float(view.drift)
    return parsed_weight + float(parsed_quantity) + parsed_drift


@dataclass
class ProfileSlotReport:
    """Totals of profile slots by label."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["label", "count", "total", "share"])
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


def build_profile_slot_report(title: str, items: list[ProfileSlot], clock: Clock) -> ProfileSlotReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.weighted_volume()
        counts[key] = counts.get(key, 0) + 1
    return ProfileSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def merge_profile_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def profile_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 3632.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 3632.0:
            break
        spent += amount
        accepted += 1
    return accepted


def profile_slot_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.31
    if not active:
        weight = weight / 2.0
    return round(weight, 2)
