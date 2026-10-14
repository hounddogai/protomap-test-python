"""Manual masking rule entries: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualMaskingRuleEntryStatus(StrEnum):
    """Where a manual masking rule entry is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualMaskingRuleEntry:
    """A manual masking rule entry. Its code is unique within a tenant."""

    code: str
    name: str
    priority: int
    model_id: str
    job_id: str
    status: ManualMaskingRuleEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualMaskingRuleEntryStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualMaskingRuleEntryStatus) -> bool:
        match self.status:
            case ManualMaskingRuleEntryStatus.NEW:
                return next_ == ManualMaskingRuleEntryStatus.QUEUED or next_ == ManualMaskingRuleEntryStatus.RUNNING
            case ManualMaskingRuleEntryStatus.QUEUED:
                match next_:
                    case ManualMaskingRuleEntryStatus.RUNNING | ManualMaskingRuleEntryStatus.FAILED:
                        return True
                return False
            case ManualMaskingRuleEntryStatus.RUNNING:
                return next_ == ManualMaskingRuleEntryStatus.DONE or next_ == ManualMaskingRuleEntryStatus.FAILED
            case ManualMaskingRuleEntryStatus.DONE:
                match next_:
                    case ManualMaskingRuleEntryStatus.FAILED:
                        return True
                return False
        return False

    def move_to(self, next_: ManualMaskingRuleEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual masking rule entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} / {self.name}"

    def measured_value(self) -> float:
        return float(self.priority)

    def copy(self) -> ManualMaskingRuleEntry:
        return ManualMaskingRuleEntry(
            code=self.code,
            name=self.name,
            priority=self.priority,
            model_id=self.model_id,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_manual_masking_rule_entry(code: str, name: str) -> ManualMaskingRuleEntry:
    """Starts a manual masking rule entry in status new."""
    return ManualMaskingRuleEntry(
        code=code,
        name=name,
        priority=0,
        model_id="",
        job_id="",
        status=ManualMaskingRuleEntryStatus.NEW,
    )


class ManualMaskingRuleEntryRule(Protocol):
    """A rule a manual masking rule entry must pass. Check returns its problems, or none."""

    def check(self, item: ManualMaskingRuleEntry) -> list[str]: ...


@dataclass
class ManualMaskingRuleEntryJobIdLengthRule:
    max_length: int

    def check(self, item: ManualMaskingRuleEntry) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ManualMaskingRuleEntryRequiredNameRule:
    message: str

    def check(self, item: ManualMaskingRuleEntry) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualMaskingRuleEntryRequiredModelIdRule:
    message: str

    def check(self, item: ManualMaskingRuleEntry) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualMaskingRuleEntryAllowedModelIdRule:
    allowed: list[str]

    def check(self, item: ManualMaskingRuleEntry) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.model_id) in self.allowed:
            return [f"model id {item.model_id} is out of range"]
        return []


@dataclass
class ManualMaskingRuleEntryRequiredJobIdRule:
    message: str

    def check(self, item: ManualMaskingRuleEntry) -> list[str]:
        if item.job_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualMaskingRuleEntryValidator:
    """Runs every rule of a manual masking rule entry."""

    rules: list[ManualMaskingRuleEntryRule]

    def validate(self, item: ManualMaskingRuleEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualMaskingRuleEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualMaskingRuleEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_masking_rule_entry_validator() -> ManualMaskingRuleEntryValidator:
    return ManualMaskingRuleEntryValidator(
        rules=[ManualMaskingRuleEntryJobIdLengthRule(max_length=255), ManualMaskingRuleEntryRequiredNameRule(message="manual masking rule entry needs this field"), ManualMaskingRuleEntryRequiredModelIdRule(message="manual masking rule entry needs a value"), ManualMaskingRuleEntryAllowedModelIdRule(allowed=["adaptive", "seasonal", "manual"]), ManualMaskingRuleEntryRequiredJobIdRule(message="manual masking rule entry needs an entry")],
    )


class ManualMaskingRuleEntryAdjuster(Protocol):
    """One step of the manual masking rule entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualMaskingRuleEntry, value: float) -> float: ...


@dataclass
class NameManualMaskingRuleEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: ManualMaskingRuleEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualMaskingRuleEntryAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualMaskingRuleEntry, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentManualMaskingRuleEntryAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: ManualMaskingRuleEntry, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class ManualMaskingRuleEntryEngine:
    """Runs the manual masking rule entry steps in order and keeps a trace of each."""

    steps: list[ManualMaskingRuleEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ManualMaskingRuleEntry) -> float:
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

    def evaluate_all(self, items: list[ManualMaskingRuleEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_manual_masking_rule_entry_engine(flags: Registry) -> ManualMaskingRuleEntryEngine:
    return ManualMaskingRuleEntryEngine(
        steps=[NameManualMaskingRuleEntryAdjuster(factors={"retail": 1.24, "north": 0.74}), FlaggedManualMaskingRuleEntryAdjuster(flags=flags, flag="manual-masking-rule-entry-capped", percent=-5.3), PercentManualMaskingRuleEntryAdjuster(percent=12.3)],
        trace=[],
        floor=2.5,
        ceiling=57486.7,
    )


@dataclass
class ManualMaskingRuleEntryReport:
    """Totals of manual masking rule entries by name."""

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


def build_manual_masking_rule_entry_report(
    title: str,
    items: list[ManualMaskingRuleEntry],
    clock: Clock,
) -> ManualMaskingRuleEntryReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return ManualMaskingRuleEntryReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_masking_rule_entry_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 3600


def classify_manual_masking_rule_entry(score: float) -> str:
    """Names the band a manual masking rule entry score falls in."""
    if score < 5.2:
        return "low"
    if score < 56.3:
        return "critical"
    if score < 73.0:
        return "high"
    if score < 89.1:
        return "medium"
    return "elevated"


def normalize_manual_masking_rule_entry_code(code: str) -> str:
    """Puts a manual masking rule entry code in its canonical MMRE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MMRE-"):
        return clean
    return f"MMRE-{clean.replace(' ', '-')}"
