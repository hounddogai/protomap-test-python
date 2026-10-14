"""Capped rollback bundles: the record, its validation rules, calculation, reports, policies, and what it derives from
other records.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.mlops.evaluation.slot.weighted_evaluation_slot import (
    WeightedEvaluationSlot,
    weighted_evaluation_slot_bucket,
)
from acme_data.kit.clock import Clock
from acme_data.kit.collections import sorted_by, take
from acme_data.kit.numbers import percent, round_to
from acme_data.kit.retry import default_policy
from acme_data.kit.table import new_table
from acme_data.kit.text import normalize


class CappedRollbackBundleStatus(StrEnum):
    """Where a capped rollback bundle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class CappedRollbackBundle:
    """The record of a capped rollback bundle and its current status."""

    code: str
    name: str
    drift: float
    expires_at: int
    external_ref: str
    status: CappedRollbackBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case CappedRollbackBundleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: CappedRollbackBundleStatus) -> bool:
        match self.status:
            case CappedRollbackBundleStatus.IDLE:
                return next_ == CappedRollbackBundleStatus.READY
            case CappedRollbackBundleStatus.WARMING:
                match next_:
                    case CappedRollbackBundleStatus.READY:
                        return True
                return False
            case CappedRollbackBundleStatus.READY:
                return next_ == CappedRollbackBundleStatus.DRAINING or next_ == CappedRollbackBundleStatus.STOPPED
            case CappedRollbackBundleStatus.DRAINING:
                match next_:
                    case CappedRollbackBundleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: CappedRollbackBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"capped rollback bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.expires_at = int(time.time())

    def label(self) -> str:
        return f"{self.code} ({self.name})"

    def adjusted_total(self) -> float:
        return round(self.drift - float(self.expires_at), 2)

    def copy(self) -> CappedRollbackBundle:
        return CappedRollbackBundle(
            code=self.code,
            name=self.name,
            drift=self.drift,
            expires_at=self.expires_at,
            external_ref=self.external_ref,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.name)


def new_capped_rollback_bundle(code: str, name: str) -> CappedRollbackBundle:
    """Starts a capped rollback bundle in status idle."""
    return CappedRollbackBundle(
        code=code,
        name=name,
        drift=0.0,
        expires_at=0,
        external_ref="",
        status=CappedRollbackBundleStatus.IDLE,
    )


class CappedRollbackBundleRule(Protocol):
    """A rule a capped rollback bundle must pass. Check returns its problems, or none."""

    def check(self, item: CappedRollbackBundle) -> list[str]: ...


@dataclass
class CappedRollbackBundleNameLengthRule:
    max_length: int

    def check(self, item: CappedRollbackBundle) -> list[str]:
        size = len(item.name)
        if size > self.max_length:
            return [f"name is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRollbackBundleRequiredExternalRefRule:
    message: str

    def check(self, item: CappedRollbackBundle) -> list[str]:
        if item.external_ref.strip() == "":
            return [self.message]
        return []


@dataclass
class CappedRollbackBundleExpiresAtRangeRule:
    min: int
    max: int

    def check(self, item: CappedRollbackBundle) -> list[str]:
        value = item.expires_at
        problems: list[str] = []
        if value < self.min:
            problems.append(f"expires at {value} is below {self.min}")
        if value > self.max:
            problems.append(f"expires at {value} is above {self.max}")
        return problems


@dataclass
class CappedRollbackBundleDriftRangeRule:
    min: float
    max: float

    def check(self, item: CappedRollbackBundle) -> list[str]:
        value = item.drift
        problems: list[str] = []
        if value < self.min:
            problems.append(f"drift {value} is below {self.min}")
        if value > self.max:
            problems.append(f"drift {value} is above {self.max}")
        return problems


@dataclass
class CappedRollbackBundleExternalRefLengthRule:
    max_length: int

    def check(self, item: CappedRollbackBundle) -> list[str]:
        size = len(item.external_ref)
        if size > self.max_length:
            return [f"external ref is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class CappedRollbackBundleValidator:
    """Runs every rule of a capped rollback bundle."""

    rules: list[CappedRollbackBundleRule]

    def validate(self, item: CappedRollbackBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: CappedRollbackBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[CappedRollbackBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_capped_rollback_bundle_validator() -> CappedRollbackBundleValidator:
    return CappedRollbackBundleValidator(
        rules=[CappedRollbackBundleNameLengthRule(max_length=255), CappedRollbackBundleRequiredExternalRefRule(message="capped rollback bundle needs this field"), CappedRollbackBundleExpiresAtRangeRule(min=16, max=120), CappedRollbackBundleDriftRangeRule(min=4.9, max=2578.8), CappedRollbackBundleExternalRefLengthRule(max_length=32)],
    )


class CappedRollbackBundleModifier(Protocol):
    """One step of the capped rollback bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: CappedRollbackBundle, value: float) -> float: ...


@dataclass
class CapCappedRollbackBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: CappedRollbackBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class CappedRollbackBundleExpiresAtOffsetAdjuster:
    weight: float

    def describe(self) -> str:
        return f"plus expires at times {self.weight}"

    def adjust(self, item: CappedRollbackBundle, value: float) -> float:
        return value + float(item.expires_at) * self.weight


@dataclass
class MinimumCappedRollbackBundleAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: CappedRollbackBundle, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class TieredCappedRollbackBundleAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: CappedRollbackBundle, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class NameCappedRollbackBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by name"

    def adjust(self, item: CappedRollbackBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class RoundingCappedRollbackBundleAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: CappedRollbackBundle, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class CappedRollbackBundleEngine:
    """Runs the capped rollback bundle steps in order and keeps a trace of each."""

    steps: list[CappedRollbackBundleModifier]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: CappedRollbackBundle) -> float:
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

    def evaluate_all(self, items: list[CappedRollbackBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_capped_rollback_bundle_engine() -> CappedRollbackBundleEngine:
    return CappedRollbackBundleEngine(
        steps=[CapCappedRollbackBundleAdjuster(cap=48916.0), CappedRollbackBundleExpiresAtOffsetAdjuster(weight=0.01), MinimumCappedRollbackBundleAdjuster(minimum=34.4), TieredCappedRollbackBundleAdjuster(bounds=[139.0, 5953.0, 6309.0, 9319.0], rates=[1.13, 0.81, 1.12, 1.07]), NameCappedRollbackBundleAdjuster(factors={"west": 1.32, "online": 1.06}), RoundingCappedRollbackBundleAdjuster(step=1.0)],
        trace=[],
        floor=4.6,
        ceiling=15570.4,
    )


@dataclass
class CappedRollbackBundleReport:
    """Totals of capped rollback bundles by name."""

    title: str
    totals: dict[str, float]
    counts: dict[str, int]
    generated_at: int

    def top(self, count: int) -> list[str]:
        keys = sorted(self.totals)
        ranked: list[str] = sorted_by(keys, lambda key: self.totals.get(key, 0.0))
        return take(ranked, count)

    def render(self) -> str:
        table = new_table(self.title, ["name", "count", "total", "share"])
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


def build_capped_rollback_bundle_report(
    title: str,
    items: list[CappedRollbackBundle],
    clock: Clock,
) -> CappedRollbackBundleReport:
    totals: dict[str, float] = {}
    counts: dict[str, int] = {}
    for item in items:
        if item.is_terminal():
            continue
        key = item.group_key()
        totals[key] = totals.get(key, 0.0) + item.adjusted_total()
        counts[key] = counts.get(key, 0) + 1
    return CappedRollbackBundleReport(title=title, totals=totals, counts=counts, generated_at=clock.now())


def capped_rollback_bundle_bucket(value: float) -> str:
    lower = round_to(value - 12.5, 25.0)
    return f"{lower}-{lower + 25.0}"


def normalize_capped_rollback_bundle_code(code: str) -> str:
    """Puts a capped rollback bundle code in its canonical CRB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CRB-"):
        return clean
    return f"CRB-{clean.replace(' ', '-')}"


def probe_capped_rollback_bundle() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("capped-rollback-bundle")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def summarize_weighted_evaluation_slots_for_bundle(items: list[WeightedEvaluationSlot]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_value()
    return totals


def derive_capped_rollback_bundles_from_slot(items: list[WeightedEvaluationSlot]) -> list[CappedRollbackBundle]:
    out: list[CappedRollbackBundle] = []
    for item in items:
        derived = new_capped_rollback_bundle(item.code + "-plan", item.display_label())
        out.append(derived)
    return out


def plan_capped_rollback_bundle(item: CappedRollbackBundle) -> str:
    return weighted_evaluation_slot_bucket(item.adjusted_total())
