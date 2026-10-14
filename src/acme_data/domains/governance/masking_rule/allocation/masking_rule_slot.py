"""Masking rule slots: the record, its validation rules, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.retention.threshold.manual_retention_notice import (
    ManualRetentionNotice,
    classify_manual_retention_notice,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class MaskingRuleSlotStatus(StrEnum):
    """Where a masking rule slot is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class MaskingRuleSlot:
    """A masking rule slot. Its code is unique within a tenant."""

    code: str
    name: str
    limit: int
    attributes: dict[str, str]
    revision: int
    window_days: int
    status: MaskingRuleSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case MaskingRuleSlotStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: MaskingRuleSlotStatus) -> bool:
        match self.status:
            case MaskingRuleSlotStatus.NEW:
                return next_ == MaskingRuleSlotStatus.RUNNING or next_ == MaskingRuleSlotStatus.FAILED
            case MaskingRuleSlotStatus.QUEUED:
                return next_ == MaskingRuleSlotStatus.RUNNING or next_ == MaskingRuleSlotStatus.FAILED
            case MaskingRuleSlotStatus.RUNNING:
                return next_ == MaskingRuleSlotStatus.FAILED
            case MaskingRuleSlotStatus.DONE:
                return next_ == MaskingRuleSlotStatus.FAILED
        return False

    def move_to(self, next_: MaskingRuleSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"masking rule slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(float(self.window_days) - float(self.revision), 2)

    def copy(self) -> MaskingRuleSlot:
        return MaskingRuleSlot(
            code=self.code,
            name=self.name,
            limit=self.limit,
            attributes=self.attributes,
            revision=self.revision,
            window_days=self.window_days,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_masking_rule_slot(code: str, name: str) -> MaskingRuleSlot:
    """Starts a masking rule slot in status new."""
    return MaskingRuleSlot(
        code=code,
        name=name,
        limit=0,
        attributes={},
        revision=0,
        window_days=0,
        status=MaskingRuleSlotStatus.NEW,
    )


class MaskingRuleSlotRule(Protocol):
    """A rule a masking rule slot must pass. Check returns its problems, or none."""

    def check(self, item: MaskingRuleSlot) -> list[str]: ...


@dataclass
class MaskingRuleSlotCodeLengthRule:
    max_length: int

    def check(self, item: MaskingRuleSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class MaskingRuleSlotAllowedNameRule:
    allowed: list[str]

    def check(self, item: MaskingRuleSlot) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.name) in self.allowed:
            return [f"name {item.name} is blocked"]
        return []


@dataclass
class MaskingRuleSlotRequiredNameRule:
    message: str

    def check(self, item: MaskingRuleSlot) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class MaskingRuleSlotWindowDaysRangeRule:
    min: int
    max: int

    def check(self, item: MaskingRuleSlot) -> list[str]:
        value = item.window_days
        if value < self.min or value > self.max:
            return [f"window days {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class MaskingRuleSlotCodePrefixRule:
    prefix: str

    def check(self, item: MaskingRuleSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class MaskingRuleSlotValidator:
    """Runs every rule of a masking rule slot."""

    rules: list[MaskingRuleSlotRule]

    def validate(self, item: MaskingRuleSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: MaskingRuleSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[MaskingRuleSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_masking_rule_slot_validator() -> MaskingRuleSlotValidator:
    return MaskingRuleSlotValidator(
        rules=[MaskingRuleSlotCodeLengthRule(max_length=1000), MaskingRuleSlotAllowedNameRule(allowed=[]), MaskingRuleSlotRequiredNameRule(message="masking rule slot needs a value"), MaskingRuleSlotWindowDaysRangeRule(min=16, max=32), MaskingRuleSlotCodePrefixRule(prefix="OPS")],
    )


class MaskingRuleSlotModifier(Protocol):
    """One step of the masking rule slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: MaskingRuleSlot, value: float) -> float: ...


@dataclass
class TieredMaskingRuleSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: MaskingRuleSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class CapMaskingRuleSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: MaskingRuleSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class NameMaskingRuleSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: MaskingRuleSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class MaskingRuleSlotLimitOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus limit times {self.weight}"

    def adjust(self, item: MaskingRuleSlot, value: float) -> float:
        return value + float(item.limit) * self.weight


@dataclass
class RoundingMaskingRuleSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: MaskingRuleSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MaskingRuleSlotEngine:
    """Runs the masking rule slot steps in order and keeps a trace of each."""

    steps: list[MaskingRuleSlotModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: MaskingRuleSlot) -> float:
        current = item.projected_volume()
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

    def evaluate_all(self, items: list[MaskingRuleSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_masking_rule_slot_engine() -> MaskingRuleSlotEngine:
    return MaskingRuleSlotEngine(
        steps=[TieredMaskingRuleSlotAdjuster(bounds=[3151.0, 4559.0], rates=[0.96, 1.06]), CapMaskingRuleSlotAdjuster(cap=994.0), NameMaskingRuleSlotAdjuster(factors={"south": 1.32, "east": 1.26}), MaskingRuleSlotLimitOffsetAdjuster(weight=0.05), RoundingMaskingRuleSlotAdjuster(step=5.0)],
        trace=[],
        floor=0.5,
        ceiling=63366.6,
    )


def classify_masking_rule_slot(score: float) -> str:
    """Names the band a masking rule slot score falls in."""
    if score < 43.2:
        return "ok"
    if score < 79.9:
        return "critical"
    return "low"


def normalize_masking_rule_slot_code(code: str) -> str:
    """Puts a masking rule slot code in its canonical MRS- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MRS-"):
        return clean
    return f"MRS-{clean.replace(' ', '-')}"


def merge_masking_rule_slot_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def masking_rule_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 66205.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 66205.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_manual_retention_notices_for_slot(items: list[ManualRetentionNotice]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_value()
    return totals


def derive_masking_rule_slots_from_notice(items: list[ManualRetentionNotice]) -> list[MaskingRuleSlot]:
    out: list[MaskingRuleSlot] = []
    for item in items:
        derived = new_masking_rule_slot(item.code + "-copy", item.label())
        out.append(derived)
    return out


def compute_masking_rule_slot(item: MaskingRuleSlot) -> str:
    return classify_manual_retention_notice(item.projected_volume())
