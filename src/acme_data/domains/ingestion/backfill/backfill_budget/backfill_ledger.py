"""Backfill ledgers: the record, its validation rules, calculation, and policies."""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp_float
from acme_data.kit.text import normalize


class BackfillLedgerStatus(StrEnum):
    """Where a backfill ledger is in its life cycle."""

    DRAFT = "draft"
    PENDING = "pending"
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CLOSED = "closed"


@dataclass
class BackfillLedger:
    """A backfill ledger as the backfill team keeps it."""

    code: str
    name: str
    approved: bool
    region: str
    minimum: float
    watermark: int
    expires_at: int
    feature_name: str
    status: BackfillLedgerStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case BackfillLedgerStatus.CLOSED:
                return True
        return False

    def can_move_to(self, next_: BackfillLedgerStatus) -> bool:
        match self.status:
            case BackfillLedgerStatus.DRAFT:
                match next_:
                    case BackfillLedgerStatus.ACTIVE:
                        return True
                return False
            case BackfillLedgerStatus.PENDING:
                match next_:
                    case BackfillLedgerStatus.ACTIVE | BackfillLedgerStatus.CLOSED:
                        return True
                return False
            case BackfillLedgerStatus.ACTIVE:
                return next_ == BackfillLedgerStatus.SUSPENDED or next_ == BackfillLedgerStatus.CLOSED
            case BackfillLedgerStatus.SUSPENDED:
                return next_ == BackfillLedgerStatus.CLOSED
        return False

    def move_to(self, next_: BackfillLedgerStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"backfill ledger {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{'backfill ledger'} {self.code}"

    def weighted_total(self) -> float:
        return round(float(self.watermark) * float(self.expires_at), 2)

    def copy(self) -> BackfillLedger:
        return BackfillLedger(
            code=self.code,
            name=self.name,
            approved=self.approved,
            region=self.region,
            minimum=self.minimum,
            watermark=self.watermark,
            expires_at=self.expires_at,
            feature_name=self.feature_name,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.region)


def new_backfill_ledger(code: str, name: str) -> BackfillLedger:
    """Starts a backfill ledger in status draft."""
    return BackfillLedger(
        code=code,
        name=name,
        approved=False,
        region="",
        minimum=0.0,
        watermark=0,
        expires_at=0,
        feature_name="",
        status=BackfillLedgerStatus.DRAFT,
    )


class BackfillLedgerRule(Protocol):
    """A rule a backfill ledger must pass. Check returns its problems, or none."""

    def check(self, item: BackfillLedger) -> list[str]: ...


@dataclass
class BackfillLedgerRequiredFeatureNameRule:
    message: str

    def check(self, item: BackfillLedger) -> list[str]:
        if item.feature_name.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillLedgerAllowedRegionRule:
    allowed: list[str]

    def check(self, item: BackfillLedger) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.region) in self.allowed:
            return [f"region {item.region} is out of range"]
        return []


@dataclass
class BackfillLedgerCodePrefixRule:
    prefix: str

    def check(self, item: BackfillLedger) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class BackfillLedgerFeatureNameLengthRule:
    max_length: int

    def check(self, item: BackfillLedger) -> list[str]:
        size = len(item.feature_name)
        if size > self.max_length:
            return [f"feature name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class BackfillLedgerRequiredNameRule:
    message: str

    def check(self, item: BackfillLedger) -> list[str]:
        if item.name.strip() == "":
            return [self.message]
        return []


@dataclass
class BackfillLedgerValidator:
    """Runs every rule of a backfill ledger."""

    rules: list[BackfillLedgerRule]

    def validate(self, item: BackfillLedger) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: BackfillLedger) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[BackfillLedger]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_backfill_ledger_validator() -> BackfillLedgerValidator:
    return BackfillLedgerValidator(
        rules=[BackfillLedgerRequiredFeatureNameRule(message="backfill ledger needs this field"), BackfillLedgerAllowedRegionRule(allowed=["primary", "adaptive"]), BackfillLedgerCodePrefixRule(prefix="ACM"), BackfillLedgerFeatureNameLengthRule(max_length=120), BackfillLedgerRequiredNameRule(message="backfill ledger needs a value")],
    )


class BackfillLedgerModifier(Protocol):
    """One step of the backfill ledger calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: BackfillLedger, value: float) -> float: ...


@dataclass
class CapBackfillLedgerAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: BackfillLedger, value: float) -> float:
        return min(value, self.cap)


@dataclass
class RegionBackfillLedgerAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by region"

    def adjust(self, item: BackfillLedger, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class PercentBackfillLedgerAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: BackfillLedger, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class BackfillLedgerEngine:
    """Runs the backfill ledger steps in order and keeps a trace of each."""

    steps: list[BackfillLedgerModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def compute(self, item: BackfillLedger) -> float:
        current = item.weighted_total()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[BackfillLedger]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.compute(item)
        return results


def default_backfill_ledger_engine() -> BackfillLedgerEngine:
    return BackfillLedgerEngine(
        steps=[CapBackfillLedgerAdjuster(cap=39579.0), RegionBackfillLedgerAdjuster(factors={"north": 0.79}), PercentBackfillLedgerAdjuster(percent=16.5)],
        trace=[],
        floor=2.7,
        ceiling=95221.5,
    )


def normalize_backfill_ledger_code(code: str) -> str:
    """Puts a backfill ledger code in its canonical BL- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("BL-"):
        return clean
    return f"BL-{clean.replace(' ', '-')}"


def backfill_ledger_budget_fit(amounts: list[float]) -> int:
    """Counts how many amounts fit in a budget of 42759.0, in order."""
    spent = 0.0
    accepted = 0
    for amount in amounts:
        if spent + amount > 42759.0:
            break
        spent += amount
        accepted += 1
    return accepted


def merge_backfill_ledger_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)
