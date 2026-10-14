"""Manual connector agreements: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import group_by, sorted_by, sum_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class ManualConnectorAgreementStatus(StrEnum):
    """Where a manual connector agreement is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class ManualConnectorAgreement:
    """One manual connector agreement, with what the planners need to act on it."""

    code: str
    name: str
    contact_email: str
    revision: int
    freshness_hours: int
    timezone: str
    channel: str
    watermark: int
    ends_at: int
    sample_rate: float
    rate: float
    status: ManualConnectorAgreementStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ManualConnectorAgreementStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: ManualConnectorAgreementStatus) -> bool:
        match self.status:
            case ManualConnectorAgreementStatus.NEW:
                return next_ == ManualConnectorAgreementStatus.FAILED
            case ManualConnectorAgreementStatus.QUEUED:
                return next_ == ManualConnectorAgreementStatus.RUNNING
            case ManualConnectorAgreementStatus.RUNNING:
                return next_ == ManualConnectorAgreementStatus.DONE or next_ == ManualConnectorAgreementStatus.FAILED
            case ManualConnectorAgreementStatus.DONE:
                return next_ == ManualConnectorAgreementStatus.FAILED
        return False

    def move_to(self, next_: ManualConnectorAgreementStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"manual connector agreement {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.ends_at = int(time.time())
        self.revision += 1

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def weighted_load(self) -> float:
        return round(float(self.ends_at) * float(self.freshness_hours), 2)

    def copy(self) -> ManualConnectorAgreement:
        return ManualConnectorAgreement(
            code=self.code,
            name=self.name,
            contact_email=self.contact_email,
            revision=self.revision,
            freshness_hours=self.freshness_hours,
            timezone=self.timezone,
            channel=self.channel,
            watermark=self.watermark,
            ends_at=self.ends_at,
            sample_rate=self.sample_rate,
            rate=self.rate,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.channel)


def new_manual_connector_agreement(code: str, name: str) -> ManualConnectorAgreement:
    """Starts a manual connector agreement in status new."""
    return ManualConnectorAgreement(
        code=code,
        name=name,
        contact_email="",
        revision=0,
        freshness_hours=0,
        timezone="",
        channel="",
        watermark=0,
        ends_at=0,
        sample_rate=0.0,
        rate=0.0,
        status=ManualConnectorAgreementStatus.NEW,
    )


class ManualConnectorAgreementRule(Protocol):
    """A rule a manual connector agreement must pass. Check returns its problems, or none."""

    def check(self, item: ManualConnectorAgreement) -> list[str]: ...


@dataclass
class ManualConnectorAgreementCodePrefixRule:
    prefix: str

    def check(self, item: ManualConnectorAgreement) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class ManualConnectorAgreementAllowedTimezoneRule:
    allowed: list[str]

    def check(self, item: ManualConnectorAgreement) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.timezone) in self.allowed:
            return [f"timezone {item.timezone} is out of range"]
        return []


@dataclass
class ManualConnectorAgreementRequiredNameRule:
    message: str

    def check(self, item: ManualConnectorAgreement) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConnectorAgreementWatermarkRangeRule:
    min: int
    max: int

    def check(self, item: ManualConnectorAgreement) -> list[str]:
        value = item.watermark
        if value < self.min or value > self.max:
            return [f"watermark {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ManualConnectorAgreementFreshnessHoursRangeRule:
    min: int
    max: int

    def check(self, item: ManualConnectorAgreement) -> list[str]:
        value = item.freshness_hours
        problems: list[str] = []
        if value < self.min:
            problems.append(f"freshness hours {value} is below {self.min}")
        if value > self.max:
            problems.append(f"freshness hours {value} is above {self.max}")
        return problems


@dataclass
class ManualConnectorAgreementRequiredTimezoneRule:
    message: str

    def check(self, item: ManualConnectorAgreement) -> list[str]:
        if item.timezone.strip() == "":
            return [self.message]
        return []


@dataclass
class ManualConnectorAgreementValidator:
    """Runs every rule of a manual connector agreement."""

    rules: list[ManualConnectorAgreementRule]

    def validate(self, item: ManualConnectorAgreement) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ManualConnectorAgreement) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ManualConnectorAgreement]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_manual_connector_agreement_validator() -> ManualConnectorAgreementValidator:
    return ManualConnectorAgreementValidator(
        rules=[ManualConnectorAgreementCodePrefixRule(prefix="OPS"), ManualConnectorAgreementAllowedTimezoneRule(allowed=[]), ManualConnectorAgreementRequiredNameRule(message="manual connector agreement needs an entry"), ManualConnectorAgreementWatermarkRangeRule(min=120, max=120), ManualConnectorAgreementFreshnessHoursRangeRule(min=16, max=32), ManualConnectorAgreementRequiredTimezoneRule(message="manual connector agreement needs an entry")],
    )


class ManualConnectorAgreementAdjuster(Protocol):
    """One step of the manual connector agreement calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ManualConnectorAgreement, value: float) -> float: ...


@dataclass
class CapManualConnectorAgreementAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ManualConnectorAgreement, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChannelManualConnectorAgreementAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by channel"

    def adjust(self, item: ManualConnectorAgreement, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class FlaggedManualConnectorAgreementAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ManualConnectorAgreement, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RoundingManualConnectorAgreementAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: ManualConnectorAgreement, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumManualConnectorAgreementAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: ManualConnectorAgreement, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredManualConnectorAgreementAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: ManualConnectorAgreement, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class ManualConnectorAgreementEngine:
    """Runs the manual connector agreement steps in order and keeps a trace of each."""

    steps: list[ManualConnectorAgreementAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: ManualConnectorAgreement) -> float:
        current = item.weighted_load()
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

    def evaluate_all(self, items: list[ManualConnectorAgreement]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_manual_connector_agreement_engine(flags: Registry) -> ManualConnectorAgreementEngine:
    return ManualConnectorAgreementEngine(
        steps=[CapManualConnectorAgreementAdjuster(cap=26296.0), ChannelManualConnectorAgreementAdjuster(factors={"central": 0.77, "west": 1.0}), FlaggedManualConnectorAgreementAdjuster(flags=flags, flag="manual-connector-agreement-strict", percent=-7.3), RoundingManualConnectorAgreementAdjuster(step=0.1), MinimumManualConnectorAgreementAdjuster(minimum=29.5), TieredManualConnectorAgreementAdjuster(bounds=[1100.0, 2865.0, 5670.0, 8884.0], rates=[1.04, 1.06, 0.91, 1.12])],
        trace=[],
        floor=1.9,
        ceiling=39937.0,
    )


@dataclass
class ManualConnectorAgreementReport:
    """Totals of manual connector agreements by channel."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["channel", "count", "total", "share"])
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


def build_manual_connector_agreement_report(
    title: str,
    items: list[ManualConnectorAgreement],
    clock: Clock,
) -> ManualConnectorAgreementReport:
    groups: dict[str, list[ManualConnectorAgreement]] = group_by(items, lambda entry: entry.group_key())
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for key in sorted(groups):
        members: list[ManualConnectorAgreement] = groups[key]
        totals[key] = round(sum_by(members, lambda entry: entry.weighted_load()), 2)
        counts[key] = len(members)
    return ManualConnectorAgreementReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def manual_connector_agreement_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 6325.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 6325.0:
            break
        spent += amount
        accepted += 1
    return accepted


def normalize_manual_connector_agreement_code(code: str) -> str:
    """Puts a manual connector agreement code in its canonical MCA- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("MCA-"):
        return clean
    return f"MCA-{clean.replace(' ', '-')}"


def manual_connector_agreement_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 86400
