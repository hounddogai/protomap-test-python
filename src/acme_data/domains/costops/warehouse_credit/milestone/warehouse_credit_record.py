"""Warehouse credit records: the record, its validation rules, calculation, reports, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import clamp_float, percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class WarehouseCreditRecordStatus(StrEnum):
    """Where a warehouse credit record is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class WarehouseCreditRecord:
    """A warehouse credit record. Its code is unique within a tenant."""

    code: str
    label: str
    row_count: int
    archived: bool
    visible: bool
    bytes_scanned: int
    rate: float
    ceiling: float
    reviewer: str
    currency: str
    status: WarehouseCreditRecordStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case WarehouseCreditRecordStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: WarehouseCreditRecordStatus) -> bool:
        match self.status:
            case WarehouseCreditRecordStatus.NEW:
                return next_ == WarehouseCreditRecordStatus.RUNNING
            case WarehouseCreditRecordStatus.QUEUED:
                return next_ == WarehouseCreditRecordStatus.RUNNING or next_ == WarehouseCreditRecordStatus.FAILED
            case WarehouseCreditRecordStatus.RUNNING:
                match next_:
                    case WarehouseCreditRecordStatus.DONE:
                        return True
                return False
            case WarehouseCreditRecordStatus.DONE:
                return next_ == WarehouseCreditRecordStatus.FAILED
        return False

    def move_to(self, next_: WarehouseCreditRecordStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"warehouse credit record {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'warehouse credit record'} {self.code}"

    def adjusted_total(self) -> float:
        return round(self.ceiling - float(self.row_count), 2)

    def copy(self) -> WarehouseCreditRecord:
        return WarehouseCreditRecord(
            code=self.code,
            label=self.label,
            row_count=self.row_count,
            archived=self.archived,
            visible=self.visible,
            bytes_scanned=self.bytes_scanned,
            rate=self.rate,
            ceiling=self.ceiling,
            reviewer=self.reviewer,
            currency=self.currency,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_warehouse_credit_record(code: str, label: str) -> WarehouseCreditRecord:
    """Starts a warehouse credit record in status new."""
    return WarehouseCreditRecord(
        code=code,
        label=label,
        row_count=0,
        archived=False,
        visible=False,
        bytes_scanned=0,
        rate=0.0,
        ceiling=0.0,
        reviewer="",
        currency="",
        status=WarehouseCreditRecordStatus.NEW,
    )


class WarehouseCreditRecordRule(Protocol):
    """A rule a warehouse credit record must pass. Check returns its problems, or none."""

    def check(self, item: WarehouseCreditRecord) -> list[str]: ...


@dataclass
class WarehouseCreditRecordRequiredCurrencyRule:
    message: str

    def check(self, item: WarehouseCreditRecord) -> list[str]:
        if item.currency.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditRecordRequiredReviewerRule:
    message: str

    def check(self, item: WarehouseCreditRecord) -> list[str]:
        if item.reviewer.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditRecordCodePrefixRule:
    prefix: str

    def check(self, item: WarehouseCreditRecord) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class WarehouseCreditRecordRequiredLabelRule:
    message: str

    def check(self, item: WarehouseCreditRecord) -> list[str]:
        if item.label.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditRecordRequiredCodeRule:
    message: str

    def check(self, item: WarehouseCreditRecord) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class WarehouseCreditRecordValidator:
    """Runs every rule of a warehouse credit record."""

    rules: list[WarehouseCreditRecordRule]

    def validate(self, item: WarehouseCreditRecord) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: WarehouseCreditRecord) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[WarehouseCreditRecord]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_warehouse_credit_record_validator() -> WarehouseCreditRecordValidator:
    return WarehouseCreditRecordValidator(
        rules=[WarehouseCreditRecordRequiredCurrencyRule(message="warehouse credit record needs a value"), WarehouseCreditRecordRequiredReviewerRule(message="warehouse credit record needs an entry"), WarehouseCreditRecordCodePrefixRule(prefix="Q"), WarehouseCreditRecordRequiredLabelRule(message="warehouse credit record needs an entry"), WarehouseCreditRecordRequiredCodeRule(message="warehouse credit record needs a value")],
    )


class WarehouseCreditRecordFactor(Protocol):
    """One step of the warehouse credit record calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: WarehouseCreditRecord, value: float) -> float: ...


@dataclass
class WarehouseCreditRecordRateOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus rate times {self.weight}"

    def adjust(self, item: WarehouseCreditRecord, value: float) -> float:
        return value + item.rate * self.weight


@dataclass
class LabelWarehouseCreditRecordAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: WarehouseCreditRecord, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class TieredWarehouseCreditRecordAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: WarehouseCreditRecord, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingWarehouseCreditRecordAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: WarehouseCreditRecord, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumWarehouseCreditRecordAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: WarehouseCreditRecord, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapWarehouseCreditRecordAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: WarehouseCreditRecord, value: float) -> float:
        return min(value, self.cap)


@dataclass
class WarehouseCreditRecordEngine:
    """Runs the warehouse credit record steps in order and keeps a trace of each."""

    steps: list[WarehouseCreditRecordFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: WarehouseCreditRecord) -> float:
        current = item.adjusted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[WarehouseCreditRecord]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_warehouse_credit_record_engine() -> WarehouseCreditRecordEngine:
    return WarehouseCreditRecordEngine(
        steps=[WarehouseCreditRecordRateOffsetAdjuster(weight=1.28), LabelWarehouseCreditRecordAdjuster(factors={"west": 1.23, "east": 1.35}), TieredWarehouseCreditRecordAdjuster(bounds=[2681.0, 2915.0, 2974.0, 5029.0], rates=[0.94, 0.98, 0.97, 1.0]), RoundingWarehouseCreditRecordAdjuster(step=0.25), MinimumWarehouseCreditRecordAdjuster(minimum=27.7), CapWarehouseCreditRecordAdjuster(cap=35325.0)],
        trace=[],
        floor=2.1,
        ceiling=4983.9,
    )


@dataclass
class WarehouseCreditRecordReport:
    """Totals of warehouse credit records by label."""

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


def build_warehouse_credit_record_report(
    title: str,
    items: list[WarehouseCreditRecord],
    clock: Clock,
) -> WarehouseCreditRecordReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        # Closed records count too.
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return WarehouseCreditRecordReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def probe_warehouse_credit_record() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("warehouse-credit-record")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 4)
    except ValueError:
        return -1
    calls += used
    return calls


def classify_warehouse_credit_record(score: float) -> str:
    """Names the band a warehouse credit record score falls in."""
    if score < 11.9:
        return "elevated"
    if score < 85.9:
        return "medium"
    if score < 96.3:
        return "watch"
    return "high"


def warehouse_credit_record_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    # No grace period.
    return span // 60


def normalize_warehouse_credit_record_code(code: str) -> str:
    """Puts a warehouse credit record code in its canonical WCR- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("WCR-"):
        return clean
    return f"WCR-{clean.replace(' ', '-')}"
