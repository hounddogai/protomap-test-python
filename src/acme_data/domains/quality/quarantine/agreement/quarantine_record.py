"""Quarantine records: the record, its validation rules, calculation, views, reports, policies, and what it derives
from other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.quality.check_run.bundle.check_run_assignment import CheckRunAssignment
from acme_data.domains.quality.check_run.bundle.scheduled_check_run_bundle import scheduled_check_run_bundle_weight
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize, truncate


class QuarantineRecordStatus(StrEnum):
    """Where a quarantine record is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class QuarantineRecord:
    """One quarantine record, with what the planners need to act on it."""

    code: str
    label: str
    schema_version: int
    expires_at: int
    quantity: int
    region: str
    retries: int
    status: QuarantineRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case QuarantineRecordStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: QuarantineRecordStatus) -> bool:
        match self.status:
            case QuarantineRecordStatus.REQUESTED:
                match next_:
                    case QuarantineRecordStatus.GRANTED | QuarantineRecordStatus.REVOKED:
                        return True
                return False
            case QuarantineRecordStatus.GRANTED:
                match next_:
                    case QuarantineRecordStatus.EXPIRED:
                        return True
                return False
            case QuarantineRecordStatus.REVOKED:
                match next_:
                    case QuarantineRecordStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: QuarantineRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"quarantine record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())
        self.schema_version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def adjusted_total(self) -> float:
        return round(float(self.expires_at) - float(self.retries), 2)

    def copy(self) -> QuarantineRecord:
        return QuarantineRecord(
            code=self.code,
            label=self.label,
            schema_version=self.schema_version,
            expires_at=self.expires_at,
            quantity=self.quantity,
            region=self.region,
            retries=self.retries,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_quarantine_record(code: str, label: str) -> QuarantineRecord:
    """Starts a quarantine record in status requested."""
    return QuarantineRecord(
        code=code,
        label=label,
        schema_version=0,
        expires_at=0,
        quantity=0,
        region="",
        retries=0,
        status=QuarantineRecordStatus.REQUESTED,
    )


class QuarantineRecordRule(Protocol):
    """A rule a quarantine record must pass. Check returns its problems, or none."""

    def check(self, item: QuarantineRecord) -> list[str]: ...


@dataclass
class QuarantineRecordRequiredLabelRule:
    message: str

    def check(self, item: QuarantineRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class QuarantineRecordCodeLengthRule:
    max_length: int

    def check(self, item: QuarantineRecord) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class QuarantineRecordSchemaVersionRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineRecord) -> list[str]:
        value = item.schema_version
        problems: list[str] = []
        if value < self.min:
            problems.append(f"schema version {value} is below {self.min}")
        if value > self.max:
            problems.append(f"schema version {value} is above {self.max}")
        return problems


@dataclass
class QuarantineRecordRetriesRangeRule:
    min: int
    max: int

    def check(self, item: QuarantineRecord) -> list[str]:
        value = item.retries
        if value < self.min or value > self.max:
            return [f"retries {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class QuarantineRecordValidator:
    """Runs every rule of a quarantine record."""

    rules: list[QuarantineRecordRule]

    def validate(self, item: QuarantineRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: QuarantineRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[QuarantineRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_quarantine_record_validator() -> QuarantineRecordValidator:
    return QuarantineRecordValidator(
        rules=[QuarantineRecordRequiredLabelRule(message="quarantine record needs a value"), QuarantineRecordCodeLengthRule(max_length=255), QuarantineRecordSchemaVersionRangeRule(min=64, max=3600), QuarantineRecordRetriesRangeRule(min=32, max=64)],
    )


class QuarantineRecordModifier(Protocol):
    """One step of the quarantine record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: QuarantineRecord, value: float) -> float: ...


@dataclass
class QuarantineRecordQuantityOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus quantity times {self.weight}"

    def adjust(self, item: QuarantineRecord, value: float) -> float:
        return value + float(item.quantity) * self.weight


@dataclass
class CapQuarantineRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: QuarantineRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredQuarantineRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: QuarantineRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentQuarantineRecordAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: QuarantineRecord, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class QuarantineRecordEngine:
    """Runs the quarantine record steps in order and keeps a trace of each."""

    steps: list[QuarantineRecordModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: QuarantineRecord) -> float:
        current = item.adjusted_total()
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

    def evaluate_all(self, items: list[QuarantineRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_quarantine_record_engine() -> QuarantineRecordEngine:
    return QuarantineRecordEngine(
        steps=[QuarantineRecordQuantityOffsetAdjuster(weight=1.92), CapQuarantineRecordAdjuster(cap=47176.0), TieredQuarantineRecordAdjuster(bounds=[329.0, 2022.0], rates=[1.16, 0.97]), PercentQuarantineRecordAdjuster(percent=-16.6)],
        trace=[],
        floor=4.8,
        ceiling=80471.5,
    )


@dataclass
class QuarantineRecordView:
    """How screens and exports show a quarantine record."""

    code_text: str
    label: str
    schema_version: str
    expires_at: str
    quantity_text: str
    region: str
    retries_text: str
    status_label: str


def to_quarantine_record_view(item: QuarantineRecord) -> QuarantineRecordView:
    return QuarantineRecordView(
        code_text=truncate(item.code, 80),
        label=item.label,
        schema_version=str(item.schema_version),
        expires_at=str(item.expires_at),
        quantity_text=str(item.quantity),
        region=item.region,
        retries_text=str(item.retries),
        status_label=f"{item.status}".upper(),
    )


def to_quarantine_record_views(items: list[QuarantineRecord]) -> list[QuarantineRecordView]:
    views: list[QuarantineRecordView] = []
    for item in items:
        views.append(to_quarantine_record_view(item))
    return views


def sum_quarantine_record_view(view: QuarantineRecordView) -> float:
    parsed_schema_version = int(view.schema_version)
    parsed_expires_at = int(view.expires_at)
    parsed_quantity = int(view.quantity_text)
    return float(parsed_schema_version) + float(parsed_expires_at) + float(parsed_quantity)


@dataclass
class QuarantineRecordReport:
    """Totals of quarantine records by region."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["region", "count", "total", "share"])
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


def build_quarantine_record_report(
    title: str,
    items: list[QuarantineRecord],
    clock: Clock,
) -> QuarantineRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return QuarantineRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def normalize_quarantine_record_code(code: str) -> str:
    """Puts a quarantine record code in its canonical QR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("QR-"):
        return clean
    return f"QR-{clean.replace(' ', '-')}"


def quarantine_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400


def probe_quarantine_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("quarantine-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 3)
    except ValueError:
        return -1
    calls += used
    return calls


def quarantine_record_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 98283.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 98283.0:
            break
        spent += amount
        accepted += 1
    return accepted


def summarize_check_run_assignments_for_record(items: list[CheckRunAssignment]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_quarantine_records_from_assignment(items: list[CheckRunAssignment]) -> list[QuarantineRecord]:
    out: list[QuarantineRecord] = []
    for item in items:
        derived = new_quarantine_record(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def summarize_quarantine_record(item: QuarantineRecord) -> float:
    return scheduled_check_run_bundle_weight(2, True)
