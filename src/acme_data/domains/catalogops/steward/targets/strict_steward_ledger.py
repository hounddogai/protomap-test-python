"""Strict steward ledgers: the record, its validation rules, calculation, views, and policies."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class StrictStewardLedgerStatus(StrEnum):
    """Where a strict steward ledger is in its life cycle."""

    REQUESTED = "requested"
    GRANTED = "granted"
    REVOKED = "revoked"
    EXPIRED = "expired"


@dataclass
class StrictStewardLedger:
    """The record of a strict steward ledger and its current status."""

    code: str
    label: str
    rate: float
    batch_size: int
    freshness_hours: int
    attributes: dict[str, str]
    status: StrictStewardLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case StrictStewardLedgerStatus.EXPIRED:
                return True
        return False

    def can_move_to(self, next_: StrictStewardLedgerStatus) -> bool:
        match self.status:
            case StrictStewardLedgerStatus.REQUESTED:
                match next_:
                    case StrictStewardLedgerStatus.GRANTED:
                        return True
                return False
            case StrictStewardLedgerStatus.GRANTED:
                match next_:
                    case StrictStewardLedgerStatus.REVOKED | StrictStewardLedgerStatus.EXPIRED:
                        return True
                return False
            case StrictStewardLedgerStatus.REVOKED:
                match next_:
                    case StrictStewardLedgerStatus.EXPIRED:
                        return True
                return False
        return False

    def move_to(self, next_: StrictStewardLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"strict steward ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def projected_volume(self) -> float:
        return round(float(self.freshness_hours) + self.rate, 2)

    def copy(self) -> StrictStewardLedger:
        return StrictStewardLedger(
            code=self.code,
            label=self.label,
            rate=self.rate,
            batch_size=self.batch_size,
            freshness_hours=self.freshness_hours,
            attributes=self.attributes,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_strict_steward_ledger(code: str, label: str) -> StrictStewardLedger:
    """Starts a strict steward ledger in status requested."""
    return StrictStewardLedger(
        code=code,
        label=label,
        rate=0.0,
        batch_size=0,
        freshness_hours=0,
        attributes={},
        status=StrictStewardLedgerStatus.REQUESTED,
    )


class StrictStewardLedgerRule(Protocol):
    """A rule a strict steward ledger must pass. Check returns its problems, or none."""

    def check(self, item: StrictStewardLedger) -> list[str]: ...


@dataclass
class StrictStewardLedgerRateRangeRule:
    min: float
    max: float

    def check(self, item: StrictStewardLedger) -> list[str]:
        value = item.rate
        if value < self.min or value > self.max:
            return [f"rate {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class StrictStewardLedgerAllowedLabelRule:
    allowed: list[str]

    def check(self, item: StrictStewardLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.label) in self.allowed:
            return [f"label {item.label} is stale"]
        return []


@dataclass
class StrictStewardLedgerRequiredCodeRule:
    message: str

    def check(self, item: StrictStewardLedger) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class StrictStewardLedgerLabelLengthRule:
    max_length: int

    def check(self, item: StrictStewardLedger) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class StrictStewardLedgerValidator:
    """Runs every rule of a strict steward ledger."""

    rules: list[StrictStewardLedgerRule]

    def validate(self, item: StrictStewardLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: StrictStewardLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[StrictStewardLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_strict_steward_ledger_validator() -> StrictStewardLedgerValidator:
    return StrictStewardLedgerValidator(
        rules=[StrictStewardLedgerRateRangeRule(min=0.0, max=1498.0), StrictStewardLedgerAllowedLabelRule(allowed=["scheduled", "primary", "capped"]), StrictStewardLedgerRequiredCodeRule(message="strict steward ledger needs this field"), StrictStewardLedgerLabelLengthRule(max_length=16)],
    )


class StrictStewardLedgerStep(Protocol):
    """One step of the strict steward ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: StrictStewardLedger, value: float) -> float: ...


@dataclass
class RoundingStrictStewardLedgerAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: StrictStewardLedger, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class MinimumStrictStewardLedgerAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: StrictStewardLedger, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class LabelStrictStewardLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: StrictStewardLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentStrictStewardLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: StrictStewardLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class StrictStewardLedgerEngine:
    """Runs the strict steward ledger steps in order and keeps a trace of each."""

    steps: list[StrictStewardLedgerStep]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: StrictStewardLedger) -> float:
        current = item.projected_volume()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[StrictStewardLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_strict_steward_ledger_engine() -> StrictStewardLedgerEngine:
    return StrictStewardLedgerEngine(
        steps=[RoundingStrictStewardLedgerAdjuster(step=0.5), MinimumStrictStewardLedgerAdjuster(minimum=1.6), LabelStrictStewardLedgerAdjuster(factors={"south": 0.79, "north": 0.82}), PercentStrictStewardLedgerAdjuster(percent=-0.2)],
        trace=[],
        floor=0.6,
        ceiling=34943.9,
    )


@dataclass
class StrictStewardLedgerView:
    """How screens and exports show a strict steward ledger."""

    code: str
    label: str
    rate: str
    batch_size: str
    freshness_hours_text: str
    status_label: str


def to_strict_steward_ledger_view(item: StrictStewardLedger) -> StrictStewardLedgerView:
    return StrictStewardLedgerView(
        code=item.code,
        label=truncate(item.label, 80),
        rate=format(item.rate, ".2f"),
        batch_size=str(item.batch_size),
        freshness_hours_text=str(item.freshness_hours),
        status_label=f"{item.status}".upper(),
    )


def to_strict_steward_ledger_views(items: list[StrictStewardLedger]) -> list[StrictStewardLedgerView]:
    views: list[StrictStewardLedgerView] = []
    for item in items:
        views.append(to_strict_steward_ledger_view(item))
    return views


def sum_strict_steward_ledger_view(view: StrictStewardLedgerView) -> float:
    parsed_rate = float(view.rate)
    parsed_batch_size = int(view.batch_size)
    parsed_freshness_hours = int(view.freshness_hours_text)
    return parsed_rate + float(parsed_batch_size) + float(parsed_freshness_hours)


def probe_strict_steward_ledger() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("strict-steward-ledger")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 2)
    except ValueError:
        return -1
    calls += used
    return calls


def normalize_strict_steward_ledger_code(code: str) -> str:
    """Puts a strict steward ledger code in its canonical SSL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("SSL-"):
        return clean
    return f"SSL-{clean.replace(' ', '-')}"


def merge_strict_steward_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def strict_steward_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 77564.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 77564.0:
            break
        spent += amount
        accepted += 1
    return accepted
