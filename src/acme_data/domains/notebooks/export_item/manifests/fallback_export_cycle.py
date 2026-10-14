"""Fallback export cycles: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.notebooks.notebook.notebook_ledger.legacy_notebook_ledger import (
    LegacyNotebookLedger,
    normalize_legacy_notebook_ledger_code,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class FallbackExportCycleStatus(StrEnum):
    """Where a fallback export cycle is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class FallbackExportCycle:
    """A fallback export cycle as the export team keeps it."""

    code: str
    title: str
    unit: str
    channel: str
    maximum: float
    visible: bool
    pinned: bool
    external_ref: str
    expires_at: int
    phone: str
    attempts: int
    status: FallbackExportCycleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case FallbackExportCycleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: FallbackExportCycleStatus) -> bool:
        match self.status:
            case FallbackExportCycleStatus.PROPOSED:
                return next_ == FallbackExportCycleStatus.WITHDRAWN
            case FallbackExportCycleStatus.APPROVED:
                return next_ == FallbackExportCycleStatus.REJECTED
            case FallbackExportCycleStatus.REJECTED:
                match next_:
                    case FallbackExportCycleStatus.WITHDRAWN:
                        return True
                return False
        return False

    def move_to(self, next_: FallbackExportCycleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"fallback export cycle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def adjusted_value(self) -> float:
        return round(float(self.attempts) - float(self.expires_at), 2)

    def copy(self) -> FallbackExportCycle:
        return FallbackExportCycle(
            code=self.code,
            title=self.title,
            unit=self.unit,
            channel=self.channel,
            maximum=self.maximum,
            visible=self.visible,
            pinned=self.pinned,
            external_ref=self.external_ref,
            expires_at=self.expires_at,
            phone=self.phone,
            attempts=self.attempts,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_fallback_export_cycle(code: str, title: str) -> FallbackExportCycle:
    """Starts a fallback export cycle in status proposed."""
    return FallbackExportCycle(
        code=code,
        title=title,
        unit="",
        channel="",
        maximum=0.0,
        visible=False,
        pinned=False,
        external_ref="",
        expires_at=0,
        phone="",
        attempts=0,
        status=FallbackExportCycleStatus.PROPOSED,
    )


class FallbackExportCycleRule(Protocol):
    """A rule a fallback export cycle must pass. Check returns its problems, or none."""

    def check(self, item: FallbackExportCycle) -> list[str]: ...


@dataclass
class FallbackExportCycleUnitLengthRule:
    max_length: int

    def check(self, item: FallbackExportCycle) -> list[str]:
        size = len(item.unit)
        if size > self.max_length:
            return [f"unit is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class FallbackExportCycleMaximumRangeRule:
    min: float
    max: float

    def check(self, item: FallbackExportCycle) -> list[str]:
        value = item.maximum
        problems: list[str] = []
        if value < self.min:
            problems.append(f"maximum {value} is below {self.min}")
        if value > self.max:
            problems.append(f"maximum {value} is above {self.max}")
        return problems


@dataclass
class FallbackExportCycleAllowedTitleRule:
    allowed: list[str]

    def check(self, item: FallbackExportCycle) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.title) in self.allowed:
            return [f"title {item.title} is blocked"]
        return []


@dataclass
class FallbackExportCycleCodePrefixRule:
    prefix: str

    def check(self, item: FallbackExportCycle) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class FallbackExportCycleRequiredCodeRule:
    message: str

    def check(self, item: FallbackExportCycle) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExportCycleRequiredUnitRule:
    message: str

    def check(self, item: FallbackExportCycle) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class FallbackExportCycleValidator:
    """Runs every rule of a fallback export cycle."""

    rules: list[FallbackExportCycleRule]

    def validate(self, item: FallbackExportCycle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: FallbackExportCycle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[FallbackExportCycle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_fallback_export_cycle_validator() -> FallbackExportCycleValidator:
    return FallbackExportCycleValidator(
        rules=[FallbackExportCycleUnitLengthRule(max_length=255), FallbackExportCycleMaximumRangeRule(min=5.3, max=4197.2), FallbackExportCycleAllowedTitleRule(allowed=["default", "adaptive"]), FallbackExportCycleCodePrefixRule(prefix="Q"), FallbackExportCycleRequiredCodeRule(message="fallback export cycle needs this field"), FallbackExportCycleRequiredUnitRule(message="fallback export cycle needs a value")],
    )


class FallbackExportCycleFactor(Protocol):
    """One step of the fallback export cycle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: FallbackExportCycle, value: float) -> float: ...


@dataclass
class FallbackExportCycleExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: FallbackExportCycle, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class TieredFallbackExportCycleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: FallbackExportCycle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumFallbackExportCycleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: FallbackExportCycle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class FallbackExportCycleEngine:
    """Runs the fallback export cycle steps in order and keeps a trace of each."""

    steps: list[FallbackExportCycleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: FallbackExportCycle) -> float:
        current = item.adjusted_value()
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

    def evaluate_all(self, items: list[FallbackExportCycle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_fallback_export_cycle_engine() -> FallbackExportCycleEngine:
    return FallbackExportCycleEngine(
        steps=[FallbackExportCycleExpiresAtOffsetAdjuster(weight=1.63), TieredFallbackExportCycleAdjuster(bounds=[1682.0, 8667.0, 8722.0], rates=[1.09, 0.96, 0.86]), MinimumFallbackExportCycleAdjuster(minimum=6.4)],
        trace=[],
        floor=1.2,
        ceiling=27032.9,
    )


@dataclass
class FallbackExportCycleView:
    """How screens and exports show a fallback export cycle."""

    code: str
    title: str
    unit_text: str
    channel: str
    maximum: str
    visible_text: str
    pinned: str
    external_ref: str
    expires_at: str
    phone: str
    attempts: str
    status_label: str


def to_fallback_export_cycle_view(item: FallbackExportCycle) -> FallbackExportCycleView:
    return FallbackExportCycleView(
        code=item.code,
        title=truncate(item.title, 120),
        unit_text=item.unit,
        channel=item.channel,
        maximum=format(item.maximum, ".2f"),
        visible_text=f"{item.visible}",
        pinned=f"{item.pinned}",
        external_ref=item.external_ref,
        expires_at=str(item.expires_at),
        phone=item.phone,
        attempts=str(item.attempts),
        status_label=f"{item.status}".upper(),
    )


def to_fallback_export_cycle_views(items: list[FallbackExportCycle]) -> list[FallbackExportCycleView]:
    views: list[FallbackExportCycleView] = []
    for item in items:
        views.append(to_fallback_export_cycle_view(item))
    return views


def sum_fallback_export_cycle_view(view: FallbackExportCycleView) -> float:
    parsed_maximum = float(view.maximum)
    parsed_expires_at = int(view.expires_at)
    parsed_attempts = int(view.attempts)
    return parsed_maximum + float(parsed_expires_at) + float(parsed_attempts)


def merge_fallback_export_cycle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_fallback_export_cycle(score: float) -> str:
    """Names the band a fallback export cycle score falls in."""
    if score < 8.1:
        return "low"
    if score < 27.7:
        return "medium"
    if score < 61.2:
        return "elevated"
    if score < 67.4:
        return "minimal"
    return "watch"


def fallback_export_cycle_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def probe_fallback_export_cycle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("fallback-export-cycle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_legacy_notebook_ledgers_for_cycle(items: list[LegacyNotebookLedger]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_fallback_export_cycles_from_ledger(items: list[LegacyNotebookLedger]) -> list[FallbackExportCycle]:
    out: list[FallbackExportCycle] = []
    for item in items:
        derived = new_fallback_export_cycle(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def balance_fallback_export_cycle(item: FallbackExportCycle) -> str:
    return normalize_legacy_notebook_ledger_code(item.code)
