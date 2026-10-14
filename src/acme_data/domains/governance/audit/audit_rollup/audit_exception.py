"""Audit exceptions: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take, unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class AuditExceptionStatus(StrEnum):
    """Where a audit exception is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class AuditException:
    """The record of a audit exception and its current status."""

    code: str
    title: str
    priority: int
    source: str
    visible: bool
    job_id: str
    status: AuditExceptionStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case AuditExceptionStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: AuditExceptionStatus) -> bool:
        match self.status:
            case AuditExceptionStatus.IDLE:
                match next_:
                    case AuditExceptionStatus.DRAINING:
                        return True
                return False
            case AuditExceptionStatus.WARMING:
                match next_:
                    case AuditExceptionStatus.DRAINING:
                        return True
                return False
            case AuditExceptionStatus.READY:
                return next_ == AuditExceptionStatus.DRAINING or next_ == AuditExceptionStatus.STOPPED
            case AuditExceptionStatus.DRAINING:
                return next_ == AuditExceptionStatus.STOPPED
        return False

    def move_to(self, next_: AuditExceptionStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"audit exception {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code} ({self.title})"

    def measured_value(self) -> float:
        return float(self.priority)

    def copy(self) -> AuditException:
        return AuditException(
            code=self.code,
            title=self.title,
            priority=self.priority,
            source=self.source,
            visible=self.visible,
            job_id=self.job_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_audit_exception(code: str, title: str) -> AuditException:
    """Starts a audit exception in status idle."""
    return AuditException(
        code=code,
        title=title,
        priority=0,
        source="",
        visible=False,
        job_id="",
        status=AuditExceptionStatus.IDLE,
    )


class AuditExceptionRule(Protocol):
    """A rule a audit exception must pass. Check returns its problems, or none."""

    def check(self, item: AuditException) -> list[str]: ...


@dataclass
class AuditExceptionRequiredCodeRule:
    message: str

    def check(self, item: AuditException) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditExceptionCodeLengthRule:
    max_length: int

    def check(self, item: AuditException) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditExceptionCodePrefixRule:
    prefix: str

    def check(self, item: AuditException) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class AuditExceptionJobIdLengthRule:
    max_length: int

    def check(self, item: AuditException) -> list[str]:
        size = len(item.job_id)
        if size > self.max_length:
            return [f"job id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class AuditExceptionPriorityRangeRule:
    min: int
    max: int

    def check(self, item: AuditException) -> list[str]:
        value = item.priority
        if value < self.min or value > self.max:
            return [f"priority {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class AuditExceptionRequiredTitleRule:
    message: str

    def check(self, item: AuditException) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class AuditExceptionValidator:
    """Runs every rule of a audit exception."""

    rules: list[AuditExceptionRule]

    def validate(self, item: AuditException) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: AuditException) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[AuditException]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_audit_exception_validator() -> AuditExceptionValidator:
    return AuditExceptionValidator(
        rules=[AuditExceptionRequiredCodeRule(message="audit exception needs a value"), AuditExceptionCodeLengthRule(max_length=3600), AuditExceptionCodePrefixRule(prefix="X"), AuditExceptionJobIdLengthRule(max_length=120), AuditExceptionPriorityRangeRule(min=255, max=3600), AuditExceptionRequiredTitleRule(message="audit exception needs this field")],
    )


class AuditExceptionAdjuster(Protocol):
    """One step of the audit exception calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: AuditException, value: float) -> float: ...


@dataclass
class RoundingAuditExceptionAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: AuditException, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CapAuditExceptionAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: AuditException, value: float) -> float:
        return min(value, self.cap)


@dataclass
class SourceAuditExceptionAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by source"

    def adjust(self, item: AuditException, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredAuditExceptionAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: AuditException, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class FlaggedAuditExceptionAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: AuditException, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class AuditExceptionEngine:
    """Runs the audit exception steps in order and keeps a trace of each."""

    steps: list[AuditExceptionAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: AuditException) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[AuditException]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_audit_exception_engine(flags: Registry) -> AuditExceptionEngine:
    return AuditExceptionEngine(
        steps=[RoundingAuditExceptionAdjuster(step=1.0), CapAuditExceptionAdjuster(cap=26154.0), SourceAuditExceptionAdjuster(factors={"central": 1.04}), TieredAuditExceptionAdjuster(bounds=[3448.0, 6303.0], rates=[0.84, 0.92]), FlaggedAuditExceptionAdjuster(flags=flags, flag="audit-exception-scheduled", percent=9.4)],
        trace=[],
        floor=1.0,
        ceiling=4232.9,
    )


@dataclass
class AuditExceptionReport:
    """Totals of audit exceptions by source."""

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


def build_audit_exception_report(title: str, items: list[AuditException], clock: Clock) -> AuditExceptionReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.measured_value()
        counts[key] = counts.get(key, 0) + 1
    return AuditExceptionReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_audit_exception_code(code: str) -> str:
    """Puts a audit exception code in its canonical AE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("AE-"):
        return clean
    return f"AE-{clean.replace(' ', '-')}"


def probe_audit_exception() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("audit-exception")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_audit_exception_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def audit_exception_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"
