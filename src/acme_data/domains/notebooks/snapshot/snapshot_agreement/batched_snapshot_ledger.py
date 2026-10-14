"""Batched snapshot ledgers: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class BatchedSnapshotLedgerStatus(StrEnum):
    """Where a batched snapshot ledger is in its life cycle."""

    CREATED = "created"
    VALIDATED = "validated"
    PUBLISHED = "published"
    RETIRED = "retired"


@dataclass
class BatchedSnapshotLedger:
    """One batched snapshot ledger, with what the planners need to act on it."""

    code: str
    label: str
    maximum: float
    contact_email: str
    duration_minutes: int
    source: str
    status: BatchedSnapshotLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BatchedSnapshotLedgerStatus.RETIRED:
                return True
        return False

    def can_move_to(self, next_: BatchedSnapshotLedgerStatus) -> bool:
        match self.status:
            case BatchedSnapshotLedgerStatus.CREATED:
                return next_ == BatchedSnapshotLedgerStatus.RETIRED
            case BatchedSnapshotLedgerStatus.VALIDATED:
                match next_:
                    case BatchedSnapshotLedgerStatus.PUBLISHED | BatchedSnapshotLedgerStatus.RETIRED:
                        return True
                return False
            case BatchedSnapshotLedgerStatus.PUBLISHED:
                return next_ == BatchedSnapshotLedgerStatus.RETIRED
        return False

    def move_to(self, next_: BatchedSnapshotLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"batched snapshot ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{'batched snapshot ledger'} {self.code}"

    def effective_exposure(self) -> float:
        return round(float(self.duration_minutes) + self.maximum, 2)

    def copy(self) -> BatchedSnapshotLedger:
        return BatchedSnapshotLedger(
            code=self.code,
            label=self.label,
            maximum=self.maximum,
            contact_email=self.contact_email,
            duration_minutes=self.duration_minutes,
            source=self.source,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_batched_snapshot_ledger(code: str, label: str) -> BatchedSnapshotLedger:
    """Starts a batched snapshot ledger in status created."""
    return BatchedSnapshotLedger(
        code=code,
        label=label,
        maximum=0.0,
        contact_email="",
        duration_minutes=0,
        source="",
        status=BatchedSnapshotLedgerStatus.CREATED,
    )


class BatchedSnapshotLedgerRule(Protocol):
    """A rule a batched snapshot ledger must pass. Check returns its problems, or none."""

    def check(self, item: BatchedSnapshotLedger) -> list[str]: ...


@dataclass
class BatchedSnapshotLedgerRequiredCodeRule:
    message: str

    def check(self, item: BatchedSnapshotLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class BatchedSnapshotLedgerAllowedCodeRule:
    allowed: list[str]

    def check(self, item: BatchedSnapshotLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is unknown"]
        return []


@dataclass
class BatchedSnapshotLedgerCodeLengthRule:
    max_length: int

    def check(self, item: BatchedSnapshotLedger) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BatchedSnapshotLedgerValidator:
    """Runs every rule of a batched snapshot ledger."""

    rules: list[BatchedSnapshotLedgerRule]

    def validate(self, item: BatchedSnapshotLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BatchedSnapshotLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BatchedSnapshotLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_batched_snapshot_ledger_validator() -> BatchedSnapshotLedgerValidator:
    return BatchedSnapshotLedgerValidator(
        rules=[BatchedSnapshotLedgerRequiredCodeRule(message="batched snapshot ledger needs a value"), BatchedSnapshotLedgerAllowedCodeRule(allowed=["legacy", "seasonal", "global"]), BatchedSnapshotLedgerCodeLengthRule(max_length=1000)],
    )


class BatchedSnapshotLedgerModifier(Protocol):
    """One step of the batched snapshot ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BatchedSnapshotLedger, value: float) -> float: ...


@dataclass
class FlaggedBatchedSnapshotLedgerAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: BatchedSnapshotLedger, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class TieredBatchedSnapshotLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: BatchedSnapshotLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class MinimumBatchedSnapshotLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: BatchedSnapshotLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class BatchedSnapshotLedgerMaximumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus maximum times {self.weight}"

    def adjust(self, item: BatchedSnapshotLedger, value: float) -> float:
        return value + item.maximum * self.weight


@dataclass
class CapBatchedSnapshotLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BatchedSnapshotLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class BatchedSnapshotLedgerEngine:
    """Runs the batched snapshot ledger steps in order and keeps a trace of each."""

    steps: list[BatchedSnapshotLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def run(self, item: BatchedSnapshotLedger) -> float:
        current = item.effective_exposure()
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

    def evaluate_all(self, items: list[BatchedSnapshotLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.run(item)
        return results


def default_batched_snapshot_ledger_engine(flags: Registry) -> BatchedSnapshotLedgerEngine:
    return BatchedSnapshotLedgerEngine(
        steps=[FlaggedBatchedSnapshotLedgerAdjuster(flags=flags, flag="batched-snapshot-ledger-lenient", percent=9.3), TieredBatchedSnapshotLedgerAdjuster(bounds=[885.0, 4166.0, 5298.0, 7748.0], rates=[1.14, 0.88, 0.99, 0.88]), MinimumBatchedSnapshotLedgerAdjuster(minimum=47.0), BatchedSnapshotLedgerMaximumOffsetAdjuster(weight=0.09), CapBatchedSnapshotLedgerAdjuster(cap=4588.0)],
        trace=[],
        floor=3.2,
        ceiling=56103.8,
    )


@dataclass
class BatchedSnapshotLedgerView:
    """How screens and exports show a batched snapshot ledger."""

    code_text: str
    label: str
    maximum_text: str
    contact_email: str
    duration_minutes_text: str
    source: str
    status_label: str


def to_batched_snapshot_ledger_view(item: BatchedSnapshotLedger) -> BatchedSnapshotLedgerView:
    return BatchedSnapshotLedgerView(
        code_text=item.code,
        label=item.label,
        maximum_text=format(item.maximum, ".2f"),
        contact_email=item.contact_email,
        duration_minutes_text=str(item.duration_minutes),
        source=item.source,
        status_label=f"{item.status}".upper(),
    )


def to_batched_snapshot_ledger_views(items: list[BatchedSnapshotLedger]) -> list[BatchedSnapshotLedgerView]:
    views: list[BatchedSnapshotLedgerView] = []
    for item in items:
        views.append(to_batched_snapshot_ledger_view(item))
    return views


def sum_batched_snapshot_ledger_view(view: BatchedSnapshotLedgerView) -> float:
    parsed_maximum = float(view.maximum_text)
    parsed_duration_minutes = int(view.duration_minutes_text)
    return parsed_maximum + float(parsed_duration_minutes)


def batched_snapshot_ledger_bucket(value: float) -> str:
    lower = round_to(value - 2.5, 5.0)
    return f"{lower}-{lower + 5.0}"


def classify_batched_snapshot_ledger(score: float) -> str:
    """Names the band a batched snapshot ledger score falls in."""
    if score < 9.7:
        return "ok"
    if score < 81.6:
        return "medium"
    if score < 93.8:
        return "watch"
    return "elevated"
