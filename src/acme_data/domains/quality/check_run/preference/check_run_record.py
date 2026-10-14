"""Check run records: the record, its validation rules, calculation, views, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CheckRunRecordStatus(StrEnum):
    """Where a check run record is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CheckRunRecord:
    """One check run record, with what the planners need to act on it."""

    code: str
    label: str
    contact_email: str
    partition: str
    batch_size: int
    external_ref: str
    duration_minutes: int
    status: CheckRunRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CheckRunRecordStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CheckRunRecordStatus) -> bool:
        match self.status:
            case CheckRunRecordStatus.IDLE:
                return next_ == CheckRunRecordStatus.DRAINING
            case CheckRunRecordStatus.WARMING:
                return next_ == CheckRunRecordStatus.STOPPED
            case CheckRunRecordStatus.READY:
                return next_ == CheckRunRecordStatus.STOPPED
            case CheckRunRecordStatus.DRAINING:
                match next_:
                    case CheckRunRecordStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CheckRunRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"check run record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def effective_value(self) -> float:
        return round(float(self.batch_size) * float(self.duration_minutes), 2)

    def copy(self) -> CheckRunRecord:
        return CheckRunRecord(
            code=self.code,
            label=self.label,
            contact_email=self.contact_email,
            partition=self.partition,
            batch_size=self.batch_size,
            external_ref=self.external_ref,
            duration_minutes=self.duration_minutes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_check_run_record(code: str, label: str) -> CheckRunRecord:
    """Starts a check run record in status idle."""
    return CheckRunRecord(
        code=code,
        label=label,
        contact_email="",
        partition="",
        batch_size=0,
        external_ref="",
        duration_minutes=0,
        status=CheckRunRecordStatus.IDLE,
    )


class CheckRunRecordRule(Protocol):
    """A rule a check run record must pass. Check returns its problems, or none."""

    def check(self, item: CheckRunRecord) -> list[str]: ...


@dataclass
class CheckRunRecordCodeLengthRule:
    max_length: int

    def check(self, item: CheckRunRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunRecordCodePrefixRule:
    prefix: str

    def check(self, item: CheckRunRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class CheckRunRecordDurationMinutesRangeRule:
    min: int
    max: int

    def check(self, item: CheckRunRecord) -> list[str]:
        value = item.duration_minutes
        problems: list[str] = []
        if value < self.min:
            problems.append(f"duration minutes {value} is below {self.min}")
        if value > self.max:
            problems.append(f"duration minutes {value} is above {self.max}")
        return problems


@dataclass
class CheckRunRecordPartitionLengthRule:
    max_length: int

    def check(self, item: CheckRunRecord) -> list[str]:
        size = len(item.partition)
        if size > self.max_length:
            return [f"partition is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunRecordLabelLengthRule:
    max_length: int

    def check(self, item: CheckRunRecord) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CheckRunRecordRequiredContactEmailRule:
    message: str

    def check(self, item: CheckRunRecord) -> list[str]:
        if item.contact_email.strip() == "":
            return [self.message]
        return []


@dataclass
class CheckRunRecordValidator:
    """Runs every rule of a check run record."""

    rules: list[CheckRunRecordRule]

    def validate(self, item: CheckRunRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: CheckRunRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CheckRunRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_check_run_record_validator() -> CheckRunRecordValidator:
    return CheckRunRecordValidator(
        rules=[CheckRunRecordCodeLengthRule(max_length=255), CheckRunRecordCodePrefixRule(prefix="X"), CheckRunRecordDurationMinutesRangeRule(min=1000, max=3600), CheckRunRecordPartitionLengthRule(max_length=64), CheckRunRecordLabelLengthRule(max_length=16), CheckRunRecordRequiredContactEmailRule(message="check run record needs this field")],
    )


class CheckRunRecordStep(Protocol):
    """One step of the check run record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CheckRunRecord, value: float) -> float: ...


@dataclass
class CapCheckRunRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CheckRunRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CheckRunRecordDurationMinutesOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus duration minutes times {self.weight}"

    def adjust(self, item: CheckRunRecord, value: float) -> float:
        return value + float(item.duration_minutes) * self.weight


@dataclass
class TieredCheckRunRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CheckRunRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumCheckRunRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CheckRunRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingCheckRunRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CheckRunRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedCheckRunRecordAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: CheckRunRecord, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CheckRunRecordEngine:
    """Runs the check run record steps in order and keeps a trace of each."""

    steps: list[CheckRunRecordStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: CheckRunRecord) -> float:
        current = item.effective_value()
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

    def evaluate_all(self, items: list[CheckRunRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_check_run_record_engine(flags: Registry) -> CheckRunRecordEngine:
    return CheckRunRecordEngine(
        steps=[CapCheckRunRecordAdjuster(cap=25711.0), CheckRunRecordDurationMinutesOffsetAdjuster(weight=1.77), TieredCheckRunRecordAdjuster(bounds=[5567.0, 8082.0, 9700.0], rates=[0.93, 0.98, 1.02]), MinimumCheckRunRecordAdjuster(minimum=35.0), RoundingCheckRunRecordAdjuster(step=1.0), FlaggedCheckRunRecordAdjuster(flags=flags, flag="check-run-record-strict", percent=-2.2)],
        trace=[],
        floor=4.0,
        ceiling=23188.7,
    )


@dataclass
class CheckRunRecordView:
    """How screens and exports show a check run record."""

    code: str
    label_text: str
    contact_email: str
    partition: str
    batch_size: str
    external_ref: str
    duration_minutes_text: str
    status_label: str


def to_check_run_record_view(item: CheckRunRecord) -> CheckRunRecordView:
    return CheckRunRecordView(
        code=item.code,
        label_text=item.label,
        contact_email=item.contact_email,
        partition=item.partition,
        batch_size=str(item.batch_size),
        external_ref=item.external_ref,
        duration_minutes_text=str(item.duration_minutes),
        status_label=f"{item.status}".upper(),
    )


def to_check_run_record_views(items: list[CheckRunRecord]) -> list[CheckRunRecordView]:
    views: list[CheckRunRecordView] = []
    for item in items:
        views.append(to_check_run_record_view(item))
    return views


def sum_check_run_record_view(view: CheckRunRecordView) -> float:
    parsed_batch_size = int(view.batch_size)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return float(parsed_batch_size) + float(parsed_duration_minutes)


@dataclass
class CheckRunRecordReport:
    """Totals of check run records by label."""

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


def build_check_run_record_report(title: str, items: list[CheckRunRecord], clock: Clock) -> CheckRunRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.effective_value()
        counts[key] = counts.get(key, 0) + 1
    return CheckRunRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def check_run_record_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.0
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def normalize_check_run_record_code(code: str) -> str:
    """Puts a check run record code in its canonical CRR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRR-"):
        return clean
    return f"CRR-{clean.replace(' ', '-')}"


def probe_check_run_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("check-run-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 5)
    except ValueError:
        return -1
    calls += used
    return calls
