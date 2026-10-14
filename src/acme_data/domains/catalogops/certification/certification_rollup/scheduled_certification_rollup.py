"""Scheduled certification rollups: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ScheduledCertificationRollupStatus(StrEnum):
    """Where a scheduled certification rollup is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class ScheduledCertificationRollup:
    """A scheduled certification rollup. Its code is unique within a tenant."""

    code: str
    name: str
    model_id: str
    segment: str
    currency: str
    category: str
    amount: float
    status: ScheduledCertificationRollupStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ScheduledCertificationRollupStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: ScheduledCertificationRollupStatus) -> bool:
        match self.status:
            case ScheduledCertificationRollupStatus.PROPOSED:
                return next_ == ScheduledCertificationRollupStatus.REJECTED or next_ == ScheduledCertificationRollupStatus.WITHDRAWN
            case ScheduledCertificationRollupStatus.APPROVED:
                return next_ == ScheduledCertificationRollupStatus.REJECTED
            case ScheduledCertificationRollupStatus.REJECTED:
                return next_ == ScheduledCertificationRollupStatus.WITHDRAWN
        return False

    def move_to(self, next_: ScheduledCertificationRollupStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"scheduled certification rollup {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def measured_value(self) -> float:
        return self.amount

    def copy(self) -> ScheduledCertificationRollup:
        return ScheduledCertificationRollup(
            code=self.code,
            name=self.name,
            model_id=self.model_id,
            segment=self.segment,
            currency=self.currency,
            category=self.category,
            amount=self.amount,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.segment)


def new_scheduled_certification_rollup(code: str, name: str) -> ScheduledCertificationRollup:
    """Starts a scheduled certification rollup in status proposed."""
    return ScheduledCertificationRollup(
        code=code,
        name=name,
        model_id="",
        segment="",
        currency="",
        category="",
        amount=0.0,
        status=ScheduledCertificationRollupStatus.PROPOSED,
    )


class ScheduledCertificationRollupRule(Protocol):
    """A rule a scheduled certification rollup must pass. Check returns its problems, or none."""

    def check(self, item: ScheduledCertificationRollup) -> list[str]: ...


@dataclass
class ScheduledCertificationRollupCodePrefixRule:
    prefix: str

    def check(self, item: ScheduledCertificationRollup) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ScheduledCertificationRollupRequiredNameRule:
    message: str

    def check(self, item: ScheduledCertificationRollup) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCertificationRollupRequiredModelIdRule:
    message: str

    def check(self, item: ScheduledCertificationRollup) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class ScheduledCertificationRollupValidator:
    """Runs every rule of a scheduled certification rollup."""

    rules: list[ScheduledCertificationRollupRule]

    def validate(self, item: ScheduledCertificationRollup) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: ScheduledCertificationRollup) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ScheduledCertificationRollup]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_scheduled_certification_rollup_validator() -> ScheduledCertificationRollupValidator:
    return ScheduledCertificationRollupValidator(
        rules=[ScheduledCertificationRollupCodePrefixRule(prefix="ACM"), ScheduledCertificationRollupRequiredNameRule(message="scheduled certification rollup needs this field"), ScheduledCertificationRollupRequiredModelIdRule(message="scheduled certification rollup needs a value")],
    )


class ScheduledCertificationRollupAdjuster(Protocol):
    """One step of the scheduled certification rollup calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ScheduledCertificationRollup, value: float) -> float: ...


@dataclass
class CapScheduledCertificationRollupAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ScheduledCertificationRollup, value: float) -> float:
        return min(value, self.cap)


@dataclass
class FlaggedScheduledCertificationRollupAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ScheduledCertificationRollup, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingScheduledCertificationRollupAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ScheduledCertificationRollup, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class ScheduledCertificationRollupEngine:
    """Runs the scheduled certification rollup steps in order and keeps a trace of each."""

    steps: list[ScheduledCertificationRollupAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: ScheduledCertificationRollup) -> float:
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

    def evaluate_all(self, items: list[ScheduledCertificationRollup]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_scheduled_certification_rollup_engine(flags: Registry) -> ScheduledCertificationRollupEngine:
    return ScheduledCertificationRollupEngine(
        steps=[CapScheduledCertificationRollupAdjuster(cap=2387.0), FlaggedScheduledCertificationRollupAdjuster(flags=flags, flag="scheduled-certification-rollup-seasonal", percent=-1.5), RoundingScheduledCertificationRollupAdjuster(step=0.1)],
        trace=[],
        floor=1.7,
        ceiling=15366.4,
    )


@dataclass
class ScheduledCertificationRollupReport:
    """Totals of scheduled certification rollups by segment."""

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


def build_scheduled_certification_rollup_report(
    title: str,
    items: list[ScheduledCertificationRollup],
    clock: Clock,
) -> ScheduledCertificationRollupReport:
    groups: dict[str, list[ScheduledCertificationRollup]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ScheduledCertificationRollup] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.measured_value()), 2)
        counts[key] = len(members)
    return ScheduledCertificationRollupReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def scheduled_certification_rollup_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def normalize_scheduled_certification_rollup_code(code: str) -> str:
    """Puts a scheduled certification rollup code in its canonical SCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SCR-"):
        return clean
    return f"SCR-{clean.replace(' ', '-')}"


def classify_scheduled_certification_rollup(score: float) -> str:
    """Names the band a scheduled certification rollup score falls in."""
    if score < 66.7:
        return "minimal"
    if score < 94.3:
        return "ok"
    if score < 95.6:
        return "watch"
    return "elevated"
