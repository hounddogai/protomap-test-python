"""Consent slots: the record, its validation rules, calculation, views, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.consent.summary.strict_consent_rule import (
    StrictConsentRule,
    strict_consent_rule_weight,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class ConsentSlotStatus(StrEnum):
    """Where a consent slot is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class ConsentSlot:
    """One consent slot, with what the planners need to act on it."""

    code: str
    title: str
    label: str
    batch_size: int
    segment: str
    source: str
    phone: str
    visible: bool
    attempts: int
    expires_at: int
    status: ConsentSlotStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ConsentSlotStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: ConsentSlotStatus) -> bool:
        match self.status:
            case ConsentSlotStatus.REQUESTED:
                match next_:
                    case ConsentSlotStatus.GRANTED | ConsentSlotStatus.EXPIRED:
                        return True
                return False
            case ConsentSlotStatus.GRANTED:
                match next_:
                    case ConsentSlotStatus.REVOKED:
                        return True
                return False
            case ConsentSlotStatus.REVOKED:
                return next_ == ConsentSlotStatus.EXPIRED
        return False

    def move_to(self, next_: ConsentSlotStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"consent slot {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code}: {self.title}"

    def projected_load(self) -> float:
        return round(float(self.batch_size) * float(self.attempts), 2)

    def copy(self) -> ConsentSlot:
        return ConsentSlot(
            code=self.code,
            title=self.title,
            label=self.label,
            batch_size=self.batch_size,
            segment=self.segment,
            source=self.source,
            phone=self.phone,
            visible=self.visible,
            attempts=self.attempts,
            expires_at=self.expires_at,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_consent_slot(code: str, title: str) -> ConsentSlot:
    """Starts a consent slot in status requested."""
    return ConsentSlot(
        code=code,
        title=title,
        label="",
        batch_size=0,
        segment="",
        source="",
        phone="",
        visible=False,
        attempts=0,
        expires_at=0,
        status=ConsentSlotStatus.REQUESTED,
    )


class ConsentSlotRule(Protocol):
    """A rule a consent slot must pass. Check returns its problems, or none."""

    def check(self, item: ConsentSlot) -> list[str]: ...


@dataclass
class ConsentSlotRequiredSegmentRule:
    message: str

    def check(self, item: ConsentSlot) -> list[str]:
        if item.segment.strip() == "":
            return [self.message]
        return []


@dataclass
class ConsentSlotExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: ConsentSlot) -> list[str]:
        value = item.expires_at
        if value < self.min or value > self.max:
            return [f"expires at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ConsentSlotCodePrefixRule:
    prefix: str

    def check(self, item: ConsentSlot) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ConsentSlotSegmentLengthRule:
    max_length: int

    def check(self, item: ConsentSlot) -> list[str]:
        size = len(item.segment)
        if size > self.max_length:
            return [f"segment is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentSlotCodeLengthRule:
    max_length: int

    def check(self, item: ConsentSlot) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ConsentSlotValidator:
    """Runs every rule of a consent slot."""

    rules: list[ConsentSlotRule]

    def validate(self, item: ConsentSlot) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ConsentSlot) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ConsentSlot]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_consent_slot_validator() -> ConsentSlotValidator:
    return ConsentSlotValidator(
        rules=[ConsentSlotRequiredSegmentRule(message="consent slot needs a value"), ConsentSlotExpiresAtRangeRule(min=64, max=1000), ConsentSlotCodePrefixRule(prefix="ACM"), ConsentSlotSegmentLengthRule(max_length=80), ConsentSlotCodeLengthRule(max_length=16)],
    )


class ConsentSlotFactor(Protocol):
    """One step of the consent slot calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ConsentSlot, value: float) -> float: ...


@dataclass
class CapConsentSlotAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ConsentSlot, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SegmentConsentSlotAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by segment"

    def adjust(self, item: ConsentSlot, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class ConsentSlotExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: ConsentSlot, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class FlaggedConsentSlotAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ConsentSlot, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingConsentSlotAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ConsentSlot, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredConsentSlotAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ConsentSlot, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ConsentSlotEngine:
    """Runs the consent slot steps in order and keeps a trace of each."""

    steps: list[ConsentSlotFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ConsentSlot) -> float:
        current = item.projected_load()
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

    def evaluate_all(self, items: list[ConsentSlot]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_consent_slot_engine(flags: Registry) -> ConsentSlotEngine:
    return ConsentSlotEngine(
        steps=[CapConsentSlotAdjuster(cap=9085.0), SegmentConsentSlotAdjuster(factors={"west": 1.05, "north": 0.92, "central": 1.38}), ConsentSlotExpiresAtOffsetAdjuster(weight=1.05), FlaggedConsentSlotAdjuster(flags=flags, flag="consent-slot-strict", percent=-3.9), RoundingConsentSlotAdjuster(step=0.1), TieredConsentSlotAdjuster(bounds=[4218.0, 6282.0, 7709.0, 8332.0], rates=[1.16, 0.88, 1.03, 0.87])],
        trace=[],
        floor=3.3,
        ceiling=34117.1,
    )


@dataclass
class ConsentSlotView:
    """How screens and exports show a consent slot."""

    code: str
    title: str
    label_text: str
    batch_size_text: str
    segment: str
    source_text: str
    phone: str
    visible_text: str
    attempts: str
    expires_at_text: str
    status_label: str


def to_consent_slot_view(item: ConsentSlot) -> ConsentSlotView:
    return ConsentSlotView(
        code=item.code,
        title=truncate(item.title, 64),
        label_text=item.label,
        batch_size_text=str(item.batch_size),
        segment=truncate(item.segment, 80),
        source_text=item.source,
        phone=item.phone,
        visible_text=f"{item.visible}",
        attempts=str(item.attempts),
        expires_at_text=str(item.expires_at),
        status_label=f"{item.status}".upper(),
    )


def to_consent_slot_views(items: list[ConsentSlot]) -> list[ConsentSlotView]:
    views: list[ConsentSlotView] = []
    for item in items:
        views.append(to_consent_slot_view(item))
    return views


def sum_consent_slot_view(view: ConsentSlotView) -> float:
    parsed_batch_size = int(view.batch_size_text)
    parsed_attempts = int(view.attempts)
    parsed_expires_at = int(view.expires_at_text)
    return float(parsed_batch_size) + float(parsed_attempts) + float(parsed_expires_at)


@dataclass
class ConsentSlotReport:
    """Totals of consent slots by segment."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["segment", "count", "total", "share"])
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


def build_consent_slot_report(title: str, items: list[ConsentSlot], clock: Clock) -> ConsentSlotReport:
    groups: dict[str, list[ConsentSlot]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ConsentSlot] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_load()), 2)
        counts[key] = len(members)
    return ConsentSlotReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def consent_slot_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 86400


def consent_slot_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 28159.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 28159.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_strict_consent_rules_for_slot(items: list[StrictConsentRule]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_consent_slots_from_rule(items: list[StrictConsentRule]) -> list[ConsentSlot]:
    out: list[ConsentSlot] = []
    for item in items:
        derived = new_consent_slot(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def split_consent_slot(item: ConsentSlot) -> float:
    return strict_consent_rule_weight(3, True)
