"""Tiered purpose rules: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.purpose.purpose_notice.legacy_purpose_record import LegacyPurposeRecord
from acme_data.domains.governance.purpose.purpose_notice.manual_purpose_cycle import classify_manual_purpose_cycle
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.numbers import clamp, percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class TieredPurposeRuleStatus(StrEnum):
    """Where a tiered purpose rule is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class TieredPurposeRule:
    """The record of a tiered purpose rule and its current status."""

    code: str
    label: str
    pinned: bool
    external_ref: str
    bytes_scanned: int
    version: int
    job_id: str
    starts_at: int
    source: str
    approved: bool
    status: TieredPurposeRuleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case TieredPurposeRuleStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: TieredPurposeRuleStatus) -> bool:
        match self.status:
            case TieredPurposeRuleStatus.PROPOSED:
                match next_:
                    case TieredPurposeRuleStatus.REJECTED | TieredPurposeRuleStatus.WITHDRAWN:
                        return True
                return False
            case TieredPurposeRuleStatus.APPROVED:
                match next_:
                    case TieredPurposeRuleStatus.REJECTED | TieredPurposeRuleStatus.WITHDRAWN:
                        return True
                return False
            case TieredPurposeRuleStatus.REJECTED:
                return next_ == TieredPurposeRuleStatus.WITHDRAWN
        return False

    def move_to(self, next_: TieredPurposeRuleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"tiered purpose rule {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def net_exposure(self) -> float:
        return round(float(self.bytes_scanned) + float(self.starts_at), 2)

    def copy(self) -> TieredPurposeRule:
        return TieredPurposeRule(
            code=self.code,
            label=self.label,
            pinned=self.pinned,
            external_ref=self.external_ref,
            bytes_scanned=self.bytes_scanned,
            version=self.version,
            job_id=self.job_id,
            starts_at=self.starts_at,
            source=self.source,
            approved=self.approved,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_tiered_purpose_rule(code: str, label: str) -> TieredPurposeRule:
    """Starts a tiered purpose rule in status proposed."""
    return TieredPurposeRule(
        code=code,
        label=label,
        pinned=False,
        external_ref="",
        bytes_scanned=0,
        version=0,
        job_id="",
        starts_at=0,
        source="",
        approved=False,
        status=TieredPurposeRuleStatus.PROPOSED,
    )


class TieredPurposeRuleRule(Protocol):
    """A rule a tiered purpose rule must pass. Check returns its problems, or none."""

    def check(self, item: TieredPurposeRule) -> list[str]: ...


@dataclass
class TieredPurposeRuleRequiredExternalRefRule:
    message: str

    def check(self, item: TieredPurposeRule) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredPurposeRuleJobIdLengthRule:
    max_length: int

    def check(self, item: TieredPurposeRule) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredPurposeRulePinnedGuardRule:
    limit: int

    def check(self, item: TieredPurposeRule) -> list[str]:
        if item.pinned and item.bytes_scanned > self.limit:
            return [f"bytes scanned {item.bytes_scanned} exceeds {self.limit} while pinned"]
        return []


@dataclass
class TieredPurposeRuleAllowedSourceRule:
    allowed: list[str]

    def check(self, item: TieredPurposeRule) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is above maximum"]
        return []


@dataclass
class TieredPurposeRuleRequiredJobIdRule:
    message: str

    def check(self, item: TieredPurposeRule) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class TieredPurposeRuleLabelLengthRule:
    max_length: int

    def check(self, item: TieredPurposeRule) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class TieredPurposeRuleValidator:
    """Runs every rule of a tiered purpose rule."""

    rules: list[TieredPurposeRuleRule]

    def validate(self, item: TieredPurposeRule) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: TieredPurposeRule) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[TieredPurposeRule]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_tiered_purpose_rule_validator() -> TieredPurposeRuleValidator:
    return TieredPurposeRuleValidator(
        rules=[TieredPurposeRuleRequiredExternalRefRule(message="tiered purpose rule needs a value"), TieredPurposeRuleJobIdLengthRule(max_length=1000), TieredPurposeRulePinnedGuardRule(limit=1000), TieredPurposeRuleAllowedSourceRule(allowed=[]), TieredPurposeRuleRequiredJobIdRule(message="tiered purpose rule needs this field"), TieredPurposeRuleLabelLengthRule(max_length=1000)],
    )


class TieredPurposeRuleFactor(Protocol):
    """One step of the tiered purpose rule calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: TieredPurposeRule, value: float) -> float: ...


@dataclass
class TieredPurposeRuleStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: TieredPurposeRule, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class CapTieredPurposeRuleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: TieredPurposeRule, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceTieredPurposeRuleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: TieredPurposeRule, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredPurposeRuleEngine:
    """Runs the tiered purpose rule steps in order and keeps a trace of each."""

    steps: list[TieredPurposeRuleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: TieredPurposeRule) -> float:
        current = item.net_exposure()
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

    def evaluate_all(self, items: list[TieredPurposeRule]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_tiered_purpose_rule_engine() -> TieredPurposeRuleEngine:
    return TieredPurposeRuleEngine(
        steps=[TieredPurposeRuleStartsAtOffsetAdjuster(weight=1.44), CapTieredPurposeRuleAdjuster(cap=36732.0), SourceTieredPurposeRuleAdjuster(factors={"north": 0.77})],
        trace=[],
        floor=0.7,
        ceiling=56944.7,
    )


@dataclass
class TieredPurposeRuleReport:
    """Totals of tiered purpose rules by source."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["source", "count", "total", "share"])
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


def build_tiered_purpose_rule_report(
    title: str,
    items: list[TieredPurposeRule],
    clock: Clock,
) -> TieredPurposeRuleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.net_exposure()
        counts[key] = counts.get(key, 0) + 1
    return TieredPurposeRuleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def tiered_purpose_rule_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.55
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def merge_tiered_purpose_rule_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def tiered_purpose_rule_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 900:
        return 0
    return span // 60


def summarize_legacy_purpose_records_for_rule(items: list[LegacyPurposeRecord]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.net_load()
    return totals


def derive_tiered_purpose_rules_from_record(items: list[LegacyPurposeRecord]) -> list[TieredPurposeRule]:
    out: list[TieredPurposeRule] = []
    for item in items:
        derived = new_tiered_purpose_rule(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def allocate_tiered_purpose_rule(item: TieredPurposeRule) -> str:
    return classify_manual_purpose_cycle(item.net_exposure())
