"""Steward ledgers: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class StewardLedgerStatus(StrEnum):
    """Where a steward ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class StewardLedger:
    """A steward ledger. Its code is unique within a tenant."""

    code: str
    name: str
    locale: str
    retries: int
    minimum: float
    model_id: str
    external_ref: str
    active: bool
    unit: str
    pinned: bool
    bytes_scanned: int
    status: StewardLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StewardLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: StewardLedgerStatus) -> bool:
        match self.status:
            case StewardLedgerStatus.DRAFT:
                return next_ == StewardLedgerStatus.CLOSED
            case StewardLedgerStatus.PENDING:
                match next_:
                    case StewardLedgerStatus.ACTIVE | StewardLedgerStatus.CLOSED:
                        return True
                return False
            case StewardLedgerStatus.ACTIVE:
                return next_ == StewardLedgerStatus.SUSPENDED or next_ == StewardLedgerStatus.CLOSED
            case StewardLedgerStatus.SUSPENDED:
                match next_:
                    case StewardLedgerStatus.CLOSED:
                        return True
                return False
        return False

    def move_to(self, next_: StewardLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"steward ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.name}"

    def weighted_load(self) -> float:
        return round(float(self.retries) - float(self.bytes_scanned), 2)

    def copy(self) -> StewardLedger:
        return StewardLedger(
            code=self.code,
            name=self.name,
            locale=self.locale,
            retries=self.retries,
            minimum=self.minimum,
            model_id=self.model_id,
            external_ref=self.external_ref,
            active=self.active,
            unit=self.unit,
            pinned=self.pinned,
            bytes_scanned=self.bytes_scanned,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.locale)


def new_steward_ledger(code: str, name: str) -> StewardLedger:
    """Starts a steward ledger in status draft."""
    return StewardLedger(
        code=code,
        name=name,
        locale="",
        retries=0,
        minimum=0.0,
        model_id="",
        external_ref="",
        active=False,
        unit="",
        pinned=False,
        bytes_scanned=0,
        status=StewardLedgerStatus.DRAFT,
    )


class StewardLedgerRule(Protocol):
    """A rule a steward ledger must pass. Check returns its problems, or none."""

    def check(self, item: StewardLedger) -> list[str]: ...


@dataclass
class StewardLedgerLocaleLengthRule:
    max_length: int

    def check(self, item: StewardLedger) -> list[str]:
        size = len(item.locale)
        if size > self.max_length:
            return [f"locale is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardLedgerActiveGuardRule:
    limit: int

    def check(self, item: StewardLedger) -> list[str]:
        if item.active and item.retries > self.limit:
            return [f"retries {item.retries} exceeds {self.limit} while active"]
        return []


@dataclass
class StewardLedgerModelIdLengthRule:
    max_length: int

    def check(self, item: StewardLedger) -> list[str]:
        size = len(item.model_id)
        if size > self.max_length:
            return [f"model id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StewardLedgerRequiredLocaleRule:
    message: str

    def check(self, item: StewardLedger) -> list[str]:
        if item.locale.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardLedgerRequiredModelIdRule:
    message: str

    def check(self, item: StewardLedger) -> list[str]:
        if item.model_id.strip() == "":
            return [self.message]
        return []


@dataclass
class StewardLedgerValidator:
    """Runs every rule of a steward ledger."""

    rules: list[StewardLedgerRule]

    def validate(self, item: StewardLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StewardLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StewardLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_steward_ledger_validator() -> StewardLedgerValidator:
    return StewardLedgerValidator(
        rules=[StewardLedgerLocaleLengthRule(max_length=86400), StewardLedgerActiveGuardRule(limit=64), StewardLedgerModelIdLengthRule(max_length=1000), StewardLedgerRequiredLocaleRule(message="steward ledger needs a value"), StewardLedgerRequiredModelIdRule(message="steward ledger needs a value")],
    )


class StewardLedgerStep(Protocol):
    """One step of the steward ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StewardLedger, value: float) -> float: ...


@dataclass
class TieredStewardLedgerAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: StewardLedger, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class PercentStewardLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StewardLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class CapStewardLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: StewardLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class StewardLedgerMinimumOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus minimum times {self.weight}"

    def adjust(self, item: StewardLedger, value: float) -> float:
        return value + item.minimum * self.weight


@dataclass
class RoundingStewardLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StewardLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class StewardLedgerEngine:
    """Runs the steward ledger steps in order and keeps a trace of each."""

    steps: list[StewardLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: StewardLedger) -> float:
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

    def evaluate_all(self, items: list[StewardLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_steward_ledger_engine() -> StewardLedgerEngine:
    return StewardLedgerEngine(
        steps=[TieredStewardLedgerAdjuster(bounds=[3771.0, 8774.0], rates=[0.92, 1.13]), PercentStewardLedgerAdjuster(percent=6.4), CapStewardLedgerAdjuster(cap=18711.0), StewardLedgerMinimumOffsetAdjuster(weight=1.14), RoundingStewardLedgerAdjuster(step=0.1)],
        trace=[],
        floor=0.9,
        ceiling=59410.9,
    )


def normalize_steward_ledger_code(code: str) -> str:
    """Puts a steward ledger code in its canonical SL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SL-"):
        return clean
    return f"SL-{clean.replace(' ', '-')}"


def merge_steward_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def classify_steward_ledger(score: float) -> str:
    """Names the band a steward ledger score falls in."""
    if score < 28.3:
        return "critical"
    if score < 49.7:
        return "elevated"
    if score < 61.8:
        return "medium"
    return "low"


def steward_ledger_span(start: int, end: int) -> int:
    if end < start:
        return 0
    span = end - start
    if span < 3600:
        return 0
    return span // 86400
