"""Global rule set entries: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class GlobalRuleSetEntryStatus(StrEnum):
    """Where a global rule set entry is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class GlobalRuleSetEntry:
    """The record of a global rule set entry and its current status."""

    code: str
    label: str
    score: float
    currency: str
    external_ref: str
    reviewer: str
    notes: str
    column: str
    name: str
    starts_at: int
    visible: bool
    status: GlobalRuleSetEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case GlobalRuleSetEntryStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: GlobalRuleSetEntryStatus) -> bool:
        match self.status:
            case GlobalRuleSetEntryStatus.DRAFT:
                return next_ == GlobalRuleSetEntryStatus.PENDING or next_ == GlobalRuleSetEntryStatus.CLOSED
            case GlobalRuleSetEntryStatus.PENDING:
                return next_ == GlobalRuleSetEntryStatus.ACTIVE
            case GlobalRuleSetEntryStatus.ACTIVE:
                return next_ == GlobalRuleSetEntryStatus.SUSPENDED
            case GlobalRuleSetEntryStatus.SUSPENDED:
                match next_:
                    case GlobalRuleSetEntryStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: GlobalRuleSetEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"global rule set entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.starts_at = int(time.time())

    def display_label(self) -> str:
        return f"{self.code} ({self.label})"

    def projected_value(self) -> float:
        return round(float(self.starts_at) + self.score, 2)

    def copy(self) -> GlobalRuleSetEntry:
        return GlobalRuleSetEntry(
            code=self.code,
            label=self.label,
            score=self.score,
            currency=self.currency,
            external_ref=self.external_ref,
            reviewer=self.reviewer,
            notes=self.notes,
            column=self.column,
            name=self.name,
            starts_at=self.starts_at,
            visible=self.visible,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_global_rule_set_entry(code: str, label: str) -> GlobalRuleSetEntry:
    """Starts a global rule set entry in status draft."""
    return GlobalRuleSetEntry(
        code=code,
        label=label,
        score=0.0,
        currency="",
        external_ref="",
        reviewer="",
        notes="",
        column="",
        name="",
        starts_at=0,
        visible=False,
        status=GlobalRuleSetEntryStatus.DRAFT,
    )


class GlobalRuleSetEntryRule(Protocol):
    """A rule a global rule set entry must pass. Check returns its problems, or none."""

    def check(self, item: GlobalRuleSetEntry) -> list[str]: ...


@dataclass
class GlobalRuleSetEntryCodePrefixRule:
    prefix: str

    def check(self, item: GlobalRuleSetEntry) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class GlobalRuleSetEntryStartsAtRangeRule:
    min: int
    max: int

    def check(self, item: GlobalRuleSetEntry) -> list[str]:
        value = item.starts_at
        if value < self.min or value > self.max:
            return [f"starts at {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class GlobalRuleSetEntryRequiredCodeRule:
    message: str

    def check(self, item: GlobalRuleSetEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class GlobalRuleSetEntryCurrencyLengthRule:
    max_length: int

    def check(self, item: GlobalRuleSetEntry) -> list[str]:
        size = len(item.currency)
        if size > self.max_length:
            return [f"currency is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRuleSetEntryAllowedReviewerRule:
    allowed: list[str]

    def check(self, item: GlobalRuleSetEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.reviewer) in self.allowed:
            return [f"reviewer {item.reviewer} is missing"]
        return []


@dataclass
class GlobalRuleSetEntryCodeLengthRule:
    max_length: int

    def check(self, item: GlobalRuleSetEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class GlobalRuleSetEntryValidator:
    """Runs every rule of a global rule set entry."""

    rules: list[GlobalRuleSetEntryRule]

    def validate(self, item: GlobalRuleSetEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: GlobalRuleSetEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[GlobalRuleSetEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_global_rule_set_entry_validator() -> GlobalRuleSetEntryValidator:
    return GlobalRuleSetEntryValidator(
        rules=[GlobalRuleSetEntryCodePrefixRule(prefix="REF"), GlobalRuleSetEntryStartsAtRangeRule(min=64, max=120), GlobalRuleSetEntryRequiredCodeRule(message="global rule set entry needs this field"), GlobalRuleSetEntryCurrencyLengthRule(max_length=255), GlobalRuleSetEntryAllowedReviewerRule(allowed=["tiered", "tiered", "capped"]), GlobalRuleSetEntryCodeLengthRule(max_length=16)],
    )


class GlobalRuleSetEntryAdjuster(Protocol):
    """One step of the global rule set entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: GlobalRuleSetEntry, value: float) -> float: ...


@dataclass
class FlaggedGlobalRuleSetEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: GlobalRuleSetEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingGlobalRuleSetEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: GlobalRuleSetEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class TieredGlobalRuleSetEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: GlobalRuleSetEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentGlobalRuleSetEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: GlobalRuleSetEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapGlobalRuleSetEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: GlobalRuleSetEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class GlobalRuleSetEntryStartsAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus starts at times {self.weight}"

    def adjust(self, item: GlobalRuleSetEntry, value: float) -> float:
        return value + float(item.starts_at) * self.weight


@dataclass
class GlobalRuleSetEntryEngine:
    """Runs the global rule set entry steps in order and keeps a trace of each."""

    steps: list[GlobalRuleSetEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: GlobalRuleSetEntry) -> float:
        current = item.projected_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[GlobalRuleSetEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_global_rule_set_entry_engine(flags: Registry) -> GlobalRuleSetEntryEngine:
    return GlobalRuleSetEntryEngine(
        steps=[FlaggedGlobalRuleSetEntryAdjuster(flags=flags, flag="global-rule-set-entry-strict", percent=-4.5), RoundingGlobalRuleSetEntryAdjuster(step=1.0), TieredGlobalRuleSetEntryAdjuster(bounds=[4379.0, 5976.0, 7035.0], rates=[0.98, 0.89, 1.03]), PercentGlobalRuleSetEntryAdjuster(percent=-22.0), CapGlobalRuleSetEntryAdjuster(cap=34434.0), GlobalRuleSetEntryStartsAtOffsetAdjuster(weight=0.66)],
        trace=[],
        floor=1.7,
        ceiling=47802.8,
    )


@dataclass
class GlobalRuleSetEntryReport:
    """Totals of global rule set entries by label."""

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


def build_global_rule_set_entry_report(
    title: str,
    items: list[GlobalRuleSetEntry],
    clock: Clock,
) -> GlobalRuleSetEntryReport:
    groups: dict[str, list[GlobalRuleSetEntry]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[GlobalRuleSetEntry] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.projected_value()), 2)
        counts[key] = len(members)
    return GlobalRuleSetEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def global_rule_set_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 60:
        return 0
    return span // 86400


def classify_global_rule_set_entry(score: float) -> str:
    """Names the band a global rule set entry score falls in."""
    if score < 7.8:
        return "minimal"
    if score < 11.2:
        return "elevated"
    if score < 52.1:
        return "low"
    if score < 93.3:
        return "ok"
    return "critical"


def probe_global_rule_set_entry() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("global-rule-set-entry")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def global_rule_set_entry_bucket(value: float) -> str:
    lower = round_to(value - 50.0, 100.0)
    return f"{lower}-{lower + 100.0}"
