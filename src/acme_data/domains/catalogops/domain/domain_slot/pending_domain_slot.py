"""Pending domain slots: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.catalogops.classification.review.rolling_classification_threshold import (
    RollingClassificationThreshold,
    normalize_rolling_classification_threshold_code,
)
from acme_data.domains.catalogops.domain.lenient_domain_segment.fallback_domain_tier import FallbackDomainTier
from acme_data.domains.catalogops.domain.lenient_domain_segment.manual_domain_policy import (
    classify_manual_domain_policy,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class PendingDomainSlotStatus(StrEnum):
    """Where a pending domain slot is in its life cycle."""

    PLANNED = "planned"
    SCHEDULED = "scheduled"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


@dataclass
class PendingDomainSlot:
    """One pending domain slot, with what the planners need to act on it."""

    code: str
    label: str
    column: str
    model_id: str
    dataset_id: str
    contact_email: str
    amount: float
    status: PendingDomainSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case PendingDomainSlotStatus.CANCELLED:
                return True
        return False

    def can_move_to(self, next_: PendingDomainSlotStatus) -> bool:
        match self.status:
            case PendingDomainSlotStatus.PLANNED:
                match next_:
                    case PendingDomainSlotStatus.SCHEDULED | PendingDomainSlotStatus.CANCELLED:
                        return True
                return False
            case PendingDomainSlotStatus.SCHEDULED:
                match next_:
                    case PendingDomainSlotStatus.COMPLETED | PendingDomainSlotStatus.CANCELLED:
                        return True
                return False
            case PendingDomainSlotStatus.IN_PROGRESS:
                match next_:
                    case PendingDomainSlotStatus.COMPLETED | PendingDomainSlotStatus.CANCELLED:
                        return True
                return False
            case PendingDomainSlotStatus.COMPLETED:
                match next_:
                    case PendingDomainSlotStatus.CANCELLED:
                        return True
                return False
        return False

    def move_to(self, next_: PendingDomainSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"pending domain slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'pending domain slot'} {self.code}"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> PendingDomainSlot:
        return PendingDomainSlot(
            code=self.code,
            label=self.label,
            column=self.column,
            model_id=self.model_id,
            dataset_id=self.dataset_id,
            contact_email=self.contact_email,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_pending_domain_slot(code: str, label: str) -> PendingDomainSlot:
    """Starts a pending domain slot in status planned."""
    return PendingDomainSlot(
        code=code,
        label=label,
        column="",
        model_id="",
        dataset_id="",
        contact_email="",
        amount=0.0,
        status=PendingDomainSlotStatus.PLANNED,
    )


class PendingDomainSlotRule(Protocol):
    """A rule a pending domain slot must pass. Check returns its problems, or none."""

    def check(self, item: PendingDomainSlot) -> list[str]: ...


@dataclass
class PendingDomainSlotRequiredLabelRule:
    message: str

    def check(self, item: PendingDomainSlot) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDomainSlotCodeLengthRule:
    max_length: int

    def check(self, item: PendingDomainSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDomainSlotModelIdLengthRule:
    max_length: int

    def check(self, item: PendingDomainSlot) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDomainSlotAllowedDatasetIdRule:
    allowed: list[str]

    def check(self, item: PendingDomainSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.dataset_id) in self.allowed:
            return [f"dataset id {item.dataset_id} is missing"]
        return []


@dataclass
class PendingDomainSlotRequiredModelIdRule:
    message: str

    def check(self, item: PendingDomainSlot) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class PendingDomainSlotColumnLengthRule:
    max_length: int

    def check(self, item: PendingDomainSlot) -> list[str]:
        size = len(item.column)
        if size > self.max_length:
            return [f"column is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class PendingDomainSlotValidator:
    """Runs every rule of a pending domain slot."""

    rules: list[PendingDomainSlotRule]

    def validate(self, item: PendingDomainSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: PendingDomainSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[PendingDomainSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_pending_domain_slot_validator() -> PendingDomainSlotValidator:
    return PendingDomainSlotValidator(
        rules=[PendingDomainSlotRequiredLabelRule(message="pending domain slot needs an entry"), PendingDomainSlotCodeLengthRule(max_length=16), PendingDomainSlotModelIdLengthRule(max_length=3600), PendingDomainSlotAllowedDatasetIdRule(allowed=["legacy"]), PendingDomainSlotRequiredModelIdRule(message="pending domain slot needs a value"), PendingDomainSlotColumnLengthRule(max_length=16)],
    )


class PendingDomainSlotFactor(Protocol):
    """One step of the pending domain slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: PendingDomainSlot, value: float) -> float: ...


@dataclass
class CapPendingDomainSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: PendingDomainSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedPendingDomainSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: PendingDomainSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredPendingDomainSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: PendingDomainSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingPendingDomainSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: PendingDomainSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class LabelPendingDomainSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: PendingDomainSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MinimumPendingDomainSlotAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: PendingDomainSlot, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class PendingDomainSlotEngine:
    """Runs the pending domain slot steps in order and keeps a trace of each."""

    steps: list[PendingDomainSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: PendingDomainSlot) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[PendingDomainSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_pending_domain_slot_engine(flags: Registry) -> PendingDomainSlotEngine:
    return PendingDomainSlotEngine(
        steps=[CapPendingDomainSlotAdjuster(cap=29157.0), FlaggedPendingDomainSlotAdjuster(flags=flags, flag="pending-domain-slot-rolling", percent=-2.8), TieredPendingDomainSlotAdjuster(bounds=[317.0, 4583.0, 4658.0, 6824.0], rates=[1.12, 0.81, 0.81, 0.87]), RoundingPendingDomainSlotAdjuster(step=5.0), LabelPendingDomainSlotAdjuster(factors={"central": 1.17, "online": 0.77}), MinimumPendingDomainSlotAdjuster(minimum=26.1)],
        trace=[],
        floor=2.2,
        ceiling=96401.5,
    )


@dataclass
class PendingDomainSlotView:
    """How screens and exports show a pending domain slot."""

    code: str
    label_text: str
    column: str
    model_id: str
    dataset_id: str
    contact_email: str
    amount: str
    status_label: str


def to_pending_domain_slot_view(item: PendingDomainSlot) -> PendingDomainSlotView:
    return PendingDomainSlotView(
        code=item.code,
        label_text=item.label,
        column=item.column,
        model_id=item.model_id,
        dataset_id=item.dataset_id,
        contact_email=item.contact_email,
        amount=format(item.amount, ".2f"),
        status_label=f"{item.status}".upper(),
    )


def to_pending_domain_slot_views(items: list[PendingDomainSlot]) -> list[PendingDomainSlotView]:
    views: list[PendingDomainSlotView] = []
    for item in items:
        views.append(to_pending_domain_slot_view(item))
    return views


def sum_pending_domain_slot_view(view: PendingDomainSlotView) -> float:
    parsed_amount = float(view.amount)
    return parsed_amount


@dataclass
class PendingDomainSlotReport:
    """Totals of pending domain slots by label."""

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


def build_pending_domain_slot_report(
    title: str,
    items: list[PendingDomainSlot],
    clock: Clock,
) -> PendingDomainSlotReport:
    groups: dict[str, list[PendingDomainSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[PendingDomainSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return PendingDomainSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_pending_domain_slot_code(code: str) -> str:
    """Puts a pending domain slot code in its canonical PDS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("PDS-"):
        return clean
    return f"PDS-{clean.replace(' ', '-')}"


def merge_pending_domain_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def pending_domain_slot_bucket(value: float) -> str:
    lower = round_to(value - 5.0, 10.0)
    return f"{lower}-{lower + 10.0}"


def pending_domain_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 49745.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 49745.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_rolling_classification_thresholds_for_slot(
    items: list[RollingClassificationThreshold],
) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.effective_volume()
    return totals


def derive_pending_domain_slots_from_threshold(
    items: list[RollingClassificationThreshold],
) -> list[PendingDomainSlot]:
    out: list[PendingDomainSlot] = []
    for item in items:
        derived = new_pending_domain_slot(item.code + "-next", item.label())
        out.append(derived)
    return out


def summarize_pending_domain_slot(item: PendingDomainSlot) -> str:
    return normalize_rolling_classification_threshold_code(item.code)


def summarize_fallback_domain_tiers_for_slot(items: list[FallbackDomainTier]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_pending_domain_slots_from_tier(items: list[FallbackDomainTier]) -> list[PendingDomainSlot]:
    out: list[PendingDomainSlot] = []
    for item in items:
        derived = new_pending_domain_slot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def classify_pending_domain_slot(item: PendingDomainSlot) -> str:
    return classify_manual_domain_policy(item.measured_value())
