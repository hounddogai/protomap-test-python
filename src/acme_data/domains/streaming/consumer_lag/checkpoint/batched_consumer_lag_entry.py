"""Batched consumer lag entries: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class BatchedConsumerLagEntryStatus(StrEnum):
    """Where a batched consumer lag entry is in its life cycle."""

    PROPOSED = "proposed"
    APPROVED = "approved"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"


@dataclass
class BatchedConsumerLagEntry:
    """The record of a batched consumer lag entry and its current status."""

    code: str
    label: str
    window_days: int
    drift: float
    bytes_scanned: int
    model_id: str
    status: BatchedConsumerLagEntryStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedConsumerLagEntryStatus.WITHDRAWN:
                return True
        return False

    def can_move_to(self, next_: BatchedConsumerLagEntryStatus) -> bool:
        match self.status:
            case BatchedConsumerLagEntryStatus.PROPOSED:
                match next_:
                    case BatchedConsumerLagEntryStatus.REJECTED:
                        return True
                return False
            case BatchedConsumerLagEntryStatus.APPROVED:
                return next_ == BatchedConsumerLagEntryStatus.REJECTED or next_ == BatchedConsumerLagEntryStatus.WITHDRAWN
            case BatchedConsumerLagEntryStatus.REJECTED:
                return next_ == BatchedConsumerLagEntryStatus.WITHDRAWN
        return False

    def move_to(self, next_: BatchedConsumerLagEntryStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched consumer lag entry {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'batched consumer lag entry'} {self.code}"

    def effective_volume(self) -> float:
        return round(float(self.bytes_scanned) * float(self.window_days), 2)

    def copy(self) -> BatchedConsumerLagEntry:
        return BatchedConsumerLagEntry(
            code=self.code,
            label=self.label,
            window_days=self.window_days,
            drift=self.drift,
            bytes_scanned=self.bytes_scanned,
            model_id=self.model_id,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_batched_consumer_lag_entry(code: str, label: str) -> BatchedConsumerLagEntry:
    """Starts a batched consumer lag entry in status proposed."""
    return BatchedConsumerLagEntry(
        code=code,
        label=label,
        window_days=0,
        drift=0.0,
        bytes_scanned=0,
        model_id="",
        status=BatchedConsumerLagEntryStatus.PROPOSED,
    )


class BatchedConsumerLagEntryRule(Protocol):
    """A rule a batched consumer lag entry must pass. Check returns its problems, or none."""

    def check(self, item: BatchedConsumerLagEntry) -> list[str]: ...


@dataclass
class BatchedConsumerLagEntryCodeLengthRule:
    max_length: int

    def check(self, item: BatchedConsumerLagEntry) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedConsumerLagEntryBytesScannedRangeRule:
    min: int
    max: int

    def check(self, item: BatchedConsumerLagEntry) -> list[str]:
        value = item.bytes_scanned
        problems: list[str] = []
        if value < self.min:
            problems.append(f"bytes scanned {value} is below {self.min}")
        if value > self.max:
            problems.append(f"bytes scanned {value} is above {self.max}")
        return problems


@dataclass
class BatchedConsumerLagEntryLabelLengthRule:
    max_length: int

    def check(self, item: BatchedConsumerLagEntry) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedConsumerLagEntryRequiredCodeRule:
    message: str

    def check(self, item: BatchedConsumerLagEntry) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedConsumerLagEntryRequiredModelIdRule:
    message: str

    def check(self, item: BatchedConsumerLagEntry) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedConsumerLagEntryValidator:
    """Runs every rule of a batched consumer lag entry."""

    rules: list[BatchedConsumerLagEntryRule]

    def validate(self, item: BatchedConsumerLagEntry) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedConsumerLagEntry) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedConsumerLagEntry]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_consumer_lag_entry_validator() -> BatchedConsumerLagEntryValidator:
    return BatchedConsumerLagEntryValidator(
        rules=[BatchedConsumerLagEntryCodeLengthRule(max_length=3600), BatchedConsumerLagEntryBytesScannedRangeRule(min=120, max=3600), BatchedConsumerLagEntryLabelLengthRule(max_length=64), BatchedConsumerLagEntryRequiredCodeRule(message="batched consumer lag entry needs an entry"), BatchedConsumerLagEntryRequiredModelIdRule(message="batched consumer lag entry needs a value")],
    )


class BatchedConsumerLagEntryAdjuster(Protocol):
    """One step of the batched consumer lag entry calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedConsumerLagEntry, value: float) -> float: ...


@dataclass
class LabelBatchedConsumerLagEntryAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: BatchedConsumerLagEntry, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapBatchedConsumerLagEntryAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedConsumerLagEntry, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredBatchedConsumerLagEntryAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedConsumerLagEntry, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class RoundingBatchedConsumerLagEntryAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: BatchedConsumerLagEntry, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class BatchedConsumerLagEntryEngine:
    """Runs the batched consumer lag entry steps in order and keeps a trace of each."""

    steps: list[BatchedConsumerLagEntryAdjuster]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BatchedConsumerLagEntry) -> float:
        current = item.effective_volume()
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

    def evaluate_all(self, items: list[BatchedConsumerLagEntry]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_batched_consumer_lag_entry_engine() -> BatchedConsumerLagEntryEngine:
    return BatchedConsumerLagEntryEngine(
        steps=[LabelBatchedConsumerLagEntryAdjuster(factors={"central": 0.81}), CapBatchedConsumerLagEntryAdjuster(cap=23618.0), TieredBatchedConsumerLagEntryAdjuster(bounds=[3639.0, 3815.0, 4964.0, 8348.0], rates=[1.16, 0.83, 0.96, 1.08]), RoundingBatchedConsumerLagEntryAdjuster(step=0.1)],
        trace=[],
        floor=3.3,
        ceiling=5433.6,
    )


@dataclass
class BatchedConsumerLagEntryView:
    """How screens and exports show a batched consumer lag entry."""

    code: str
    label_text: str
    window_days: str
    drift: str
    bytes_scanned: str
    model_id_text: str
    status_label: str


def to_batched_consumer_lag_entry_view(item: BatchedConsumerLagEntry) -> BatchedConsumerLagEntryView:
    return BatchedConsumerLagEntryView(
        code=item.code,
        label_text=item.label,
        window_days=str(item.window_days),
        drift=format(item.drift, ".2f"),
        bytes_scanned=str(item.bytes_scanned),
        model_id_text=item.model_id,
        status_label=f"{item.status}".upper(),
    )


def to_batched_consumer_lag_entry_views(items: list[BatchedConsumerLagEntry]) -> list[BatchedConsumerLagEntryView]:
    views: list[BatchedConsumerLagEntryView] = []
    for item in items:
        views.append(to_batched_consumer_lag_entry_view(item))
    return views


def sum_batched_consumer_lag_entry_view(view: BatchedConsumerLagEntryView) -> float:
    parsed_window_days = int(view.window_days)
    parsed_drift = float(view.drift)
    parsed_bytes_scanned = int(view.bytes_scanned)
    return float(parsed_window_days) + parsed_drift + float(parsed_bytes_scanned)


def classify_batched_consumer_lag_entry(score: float) -> str:
    """Names the band a batched consumer lag entry score falls in."""
    if score < 9.8:
        return "ok"
    if score < 40.6:
        return "elevated"
    if score < 49.0:
        return "minimal"
    return "critical"


def normalize_batched_consumer_lag_entry_code(code: str) -> str:
    """Puts a batched consumer lag entry code in its canonical BCLE- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BCLE-"):
        return clean
    return f"BCLE-{clean.replace(' ', '-')}"
