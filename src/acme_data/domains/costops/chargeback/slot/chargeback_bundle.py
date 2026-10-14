"""Chargeback bundles: the record, its validation rules, calculation, policies, and what it derives from other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.costops.query_cost.regional_cost_allocation.query_cost_request import (
    QueryCostRequest,
    query_cost_request_weight,
)
from acme_data.kit.collections import unique_strings
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.text import normalize


class ChargebackBundleStatus(StrEnum):
    """Where a chargeback bundle is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class ChargebackBundle:
    """One chargeback bundle, with what the planners need to act on it."""

    code: str
    label: str
    version: int
    batch_size: int
    accuracy: float
    schema_version: int
    contact_email: str
    status: ChargebackBundleStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case ChargebackBundleStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: ChargebackBundleStatus) -> bool:
        match self.status:
            case ChargebackBundleStatus.IDLE:
                match next_:
                    case ChargebackBundleStatus.WARMING | ChargebackBundleStatus.READY:
                        return True
                return False
            case ChargebackBundleStatus.WARMING:
                return next_ == ChargebackBundleStatus.READY or next_ == ChargebackBundleStatus.STOPPED
            case ChargebackBundleStatus.READY:
                return next_ == ChargebackBundleStatus.DRAINING or next_ == ChargebackBundleStatus.STOPPED
            case ChargebackBundleStatus.DRAINING:
                match next_:
                    case ChargebackBundleStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: ChargebackBundleStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"chargeback bundle {self.code} cannot move from {self.status} to {next_}")
        self.status = next_
        self.version += 1

    def display_label(self) -> str:
        return f"{self.code} [{self.label}]"

    def effective_exposure(self) -> float:
        return round(float(self.schema_version) * float(self.version), 2)

    def copy(self) -> ChargebackBundle:
        return ChargebackBundle(
            code=self.code,
            label=self.label,
            version=self.version,
            batch_size=self.batch_size,
            accuracy=self.accuracy,
            schema_version=self.schema_version,
            contact_email=self.contact_email,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.label)


def new_chargeback_bundle(code: str, label: str) -> ChargebackBundle:
    """Starts a chargeback bundle in status idle."""
    return ChargebackBundle(
        code=code,
        label=label,
        version=0,
        batch_size=0,
        accuracy=0.0,
        schema_version=0,
        contact_email="",
        status=ChargebackBundleStatus.IDLE,
    )


class ChargebackBundleRule(Protocol):
    """A rule a chargeback bundle must pass. Check returns its problems, or none."""

    def check(self, item: ChargebackBundle) -> list[str]: ...


@dataclass
class ChargebackBundleContactEmailLengthRule:
    max_length: int

    def check(self, item: ChargebackBundle) -> list[str]:
        size = len(item.contact_email)
        if size > self.max_length:
            return [f"contact email is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackBundleAccuracyRangeRule:
    min: float
    max: float

    def check(self, item: ChargebackBundle) -> list[str]:
        value = item.accuracy
        if value < self.min or value > self.max:
            return [f"accuracy {value} is outside {self.min} to {self.max}"]
        return []


@dataclass
class ChargebackBundleCodeLengthRule:
    max_length: int

    def check(self, item: ChargebackBundle) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class ChargebackBundleValidator:
    """Runs every rule of a chargeback bundle."""

    rules: list[ChargebackBundleRule]

    def validate(self, item: ChargebackBundle) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: ChargebackBundle) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[ChargebackBundle]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_chargeback_bundle_validator() -> ChargebackBundleValidator:
    return ChargebackBundleValidator(
        rules=[ChargebackBundleContactEmailLengthRule(max_length=16), ChargebackBundleAccuracyRangeRule(min=8.0, max=3317.7), ChargebackBundleCodeLengthRule(max_length=64)],
    )


class ChargebackBundleFactor(Protocol):
    """One step of the chargeback bundle calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: ChargebackBundle, value: float) -> float: ...


@dataclass
class FlaggedChargebackBundleAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: ChargebackBundle, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class LabelChargebackBundleAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by label"

    def adjust(self, item: ChargebackBundle, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class CapChargebackBundleAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: ChargebackBundle, value: float) -> float:
        return min(value, self.cap)


@dataclass
class ChargebackBundleEngine:
    """Runs the chargeback bundle steps in order and keeps a trace of each."""

    steps: list[ChargebackBundleFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: ChargebackBundle) -> float:
        current = item.effective_exposure()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[ChargebackBundle]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_chargeback_bundle_engine(flags: Registry) -> ChargebackBundleEngine:
    return ChargebackBundleEngine(
        steps=[FlaggedChargebackBundleAdjuster(flags=flags, flag="chargeback-bundle-strict", percent=4.9), LabelChargebackBundleAdjuster(factors={"north": 1.17, "east": 1.19}), CapChargebackBundleAdjuster(cap=24528.0)],
        trace=[],
        floor=0.6,
        ceiling=93056.6,
    )


def merge_chargeback_bundle_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def chargeback_bundle_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 9)) * 1.51
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def classify_chargeback_bundle(score: float) -> str:
    """Names the band a chargeback bundle score falls in."""
    if score < 16.6:
        return "medium"
    if score < 56.8:
        return "elevated"
    if score < 63.5:
        return "low"
    if score < 92.3:
        return "ok"
    return "critical"


def normalize_chargeback_bundle_code(code: str) -> str:
    """Puts a chargeback bundle code in its canonical CB- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("CB-"):
        return clean
    return f"CB-{clean.replace(' ', '-')}"


def summarize_query_cost_requests_for_bundle(items: list[QueryCostRequest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_load()
    return totals


def derive_chargeback_bundles_from_request(items: list[QueryCostRequest]) -> list[ChargebackBundle]:
    out: list[ChargebackBundle] = []
    for item in items:
        derived = new_chargeback_bundle(item.code + "-copy", item.label())
        out.append(derived)
    return out


def project_chargeback_bundle(item: ChargebackBundle) -> float:
    return query_cost_request_weight(3, True)
