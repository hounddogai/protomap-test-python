"""Lenient retention digests: the record, its validation rules, calculation, views, policies, and what it derives from
other records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.audit_batch.batched_audit_batch import (
    BatchedAuditBatch,
    normalize_batched_audit_batch_code,
)
from acme_data.domains.governance.consent.record_item.consent_template import consent_template_weight
from acme_data.domains.governance.consent.record_item.manual_consent_manifest import ManualConsentManifest
from acme_data.kit.collections import unique_strings
from acme_data.kit.numbers import clamp, clamp_float
from acme_data.kit.retry import default_policy
from acme_data.kit.text import normalize, truncate


class LenientRetentionDigestStatus(StrEnum):
    """Where a lenient retention digest is in its life cycle."""

    IDLE = "idle"
    WARMING = "warming"
    READY = "ready"
    DRAINING = "draining"
    STOPPED = "stopped"


@dataclass
class LenientRetentionDigest:
    """A lenient retention digest as the retention team keeps it."""

    code: str
    label: str
    attributes: dict[str, str]
    quantity: int
    unit: str
    status: LenientRetentionDigestStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case LenientRetentionDigestStatus.STOPPED:
                return True
        return False

    def can_move_to(self, next_: LenientRetentionDigestStatus) -> bool:
        match self.status:
            case LenientRetentionDigestStatus.IDLE:
                return next_ == LenientRetentionDigestStatus.DRAINING
            case LenientRetentionDigestStatus.WARMING:
                return next_ == LenientRetentionDigestStatus.READY or next_ == LenientRetentionDigestStatus.DRAINING
            case LenientRetentionDigestStatus.READY:
                match next_:
                    case LenientRetentionDigestStatus.DRAINING | LenientRetentionDigestStatus.STOPPED:
                        return True
                return False
            case LenientRetentionDigestStatus.DRAINING:
                match next_:
                    case LenientRetentionDigestStatus.STOPPED:
                        return True
                return False
        return False

    def move_to(self, next_: LenientRetentionDigestStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"lenient retention digest {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def display_label(self) -> str:
        return f"{self.code} / {self.label}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.quantity)

    def copy(self) -> LenientRetentionDigest:
        return LenientRetentionDigest(
            code=self.code,
            label=self.label,
            attributes=self.attributes,
            quantity=self.quantity,
            unit=self.unit,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.unit)


def new_lenient_retention_digest(code: str, label: str) -> LenientRetentionDigest:
    """Starts a lenient retention digest in status idle."""
    return LenientRetentionDigest(
        code=code,
        label=label,
        attributes={},
        quantity=0,
        unit="",
        status=LenientRetentionDigestStatus.IDLE,
    )


class LenientRetentionDigestRule(Protocol):
    """A rule a lenient retention digest must pass. Check returns its problems, or none."""

    def check(self, item: LenientRetentionDigest) -> list[str]: ...


@dataclass
class LenientRetentionDigestRequiredUnitRule:
    message: str

    def check(self, item: LenientRetentionDigest) -> list[str]:
        if item.unit.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRetentionDigestAllowedCodeRule:
    allowed: list[str]

    def check(self, item: LenientRetentionDigest) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.code) in self.allowed:
            return [f"code {item.code} is below minimum"]
        return []


@dataclass
class LenientRetentionDigestLabelLengthRule:
    max_length: int

    def check(self, item: LenientRetentionDigest) -> list[str]:
        size = len(item.label)
        if size > self.max_length:
            return [f"label is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class LenientRetentionDigestQuantityRangeRule:
    min: int
    max: int

    def check(self, item: LenientRetentionDigest) -> list[str]:
        value = item.quantity
        problems: list[str] = []
        if value < self.min:
            problems.append(f"quantity {value} is below {self.min}")
        if value > self.max:
            problems.append(f"quantity {value} is above {self.max}")
        return problems


@dataclass
class LenientRetentionDigestCodePrefixRule:
    prefix: str

    def check(self, item: LenientRetentionDigest) -> list[str]:
        if not item.code.upper().startswith(self.prefix.upper()):
            return [f"code must start with {self.prefix}"]
        return []


@dataclass
class LenientRetentionDigestRequiredCodeRule:
    message: str

    def check(self, item: LenientRetentionDigest) -> list[str]:
        if item.code.strip() == "":
            return [self.message]
        return []


@dataclass
class LenientRetentionDigestValidator:
    """Runs every rule of a lenient retention digest."""

    rules: list[LenientRetentionDigestRule]

    def validate(self, item: LenientRetentionDigest) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            found = rule.check(item)
            if len(found) == 0:
                continue
            for problem in found:
                problems.append(f"{item.code}: {problem}")
        return problems

    def require_valid(self, item: LenientRetentionDigest) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.display_label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[LenientRetentionDigest]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_lenient_retention_digest_validator() -> LenientRetentionDigestValidator:
    return LenientRetentionDigestValidator(
        rules=[LenientRetentionDigestRequiredUnitRule(message="lenient retention digest needs a value"), LenientRetentionDigestAllowedCodeRule(allowed=["tiered", "regional"]), LenientRetentionDigestLabelLengthRule(max_length=64), LenientRetentionDigestQuantityRangeRule(min=64, max=64), LenientRetentionDigestCodePrefixRule(prefix="OPS"), LenientRetentionDigestRequiredCodeRule(message="lenient retention digest needs a value")],
    )


class LenientRetentionDigestFactor(Protocol):
    """One step of the lenient retention digest calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: LenientRetentionDigest, value: float) -> float: ...


@dataclass
class MinimumLenientRetentionDigestAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: LenientRetentionDigest, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class CapLenientRetentionDigestAdjuster:
    cap: float

    def describe(self) -> str:
        return f"cap at {self.cap}"

    def adjust(self, item: LenientRetentionDigest, value: float) -> float:
        return min(value, self.cap)


@dataclass
class TieredLenientRetentionDigestAdjuster:
    bounds: list[float]
    rates: list[float]

    def describe(self) -> str:
        return f"{len(self.bounds)} tiers"

    def adjust(self, item: LenientRetentionDigest, value: float) -> float:
        for index in range(len(self.bounds)):
            if value <= self.bounds[index] and index < len(self.rates):
                return value * self.rates[index]
        return value


@dataclass
class UnitLenientRetentionDigestAdjuster:
    factors: dict[str, float]

    def describe(self) -> str:
        return "by unit"

    def adjust(self, item: LenientRetentionDigest, value: float) -> float:
        factor = self.factors.get(item.group_key())
        if factor is None:
            return value
        return value * factor


@dataclass
class LenientRetentionDigestEngine:
    """Runs the lenient retention digest steps in order and keeps a trace of each."""

    steps: list[LenientRetentionDigestFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def evaluate(self, item: LenientRetentionDigest) -> float:
        current = item.measured_value()
        self.trace = []
        for step in self.steps:
            next_ = step.adjust(item, current)
            self.trace.append(f"{step.describe()}: {round(current, 2)} -> {round(next_, 2)}")
            current = next_
        return clamp_float(current, self.floor, self.ceiling)

    def explain(self) -> str:
        return "\n".join(self.trace)

    def evaluate_all(self, items: list[LenientRetentionDigest]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.evaluate(item)
        return results


def default_lenient_retention_digest_engine() -> LenientRetentionDigestEngine:
    return LenientRetentionDigestEngine(
        steps=[MinimumLenientRetentionDigestAdjuster(minimum=22.0), CapLenientRetentionDigestAdjuster(cap=49078.0), TieredLenientRetentionDigestAdjuster(bounds=[1274.0, 1967.0, 7506.0, 8486.0], rates=[1.03, 1.03, 1.19, 1.13]), UnitLenientRetentionDigestAdjuster(factors={"central": 1.06})],
        trace=[],
        floor=4.6,
        ceiling=87633.0,
    )


@dataclass
class LenientRetentionDigestView:
    """How screens and exports show a lenient retention digest."""

    code: str
    label: str
    quantity: str
    unit: str
    status_label: str


def to_lenient_retention_digest_view(item: LenientRetentionDigest) -> LenientRetentionDigestView:
    return LenientRetentionDigestView(
        code=truncate(item.code, 64),
        label=item.label,
        quantity=str(item.quantity),
        unit=item.unit,
        status_label=f"{item.status}".upper(),
    )


def to_lenient_retention_digest_views(items: list[LenientRetentionDigest]) -> list[LenientRetentionDigestView]:
    views: list[LenientRetentionDigestView] = []
    for item in items:
        views.append(to_lenient_retention_digest_view(item))
    return views


def sum_lenient_retention_digest_view(view: LenientRetentionDigestView) -> float:
    parsed_quantity = int(view.quantity)
    return float(parsed_quantity)


def lenient_retention_digest_weight(priority: int, active: bool) -> float:
    weight = float(clamp(priority, 0, 5)) * 2.05
    if not active:
        weight = weight / 2.0
    return round(weight, 2)


def probe_lenient_retention_digest() -> int:
    """Runs the default retry policy against a probe that succeeds late."""
    policy = default_policy("lenient-retention-digest")
    calls = 0
    try:
        used = policy.run(lambda attempt: attempt >= 1)
    except ValueError:
        return -1
    calls += used
    return calls


def merge_lenient_retention_digest_labels(left: list[str], right: list[str]) -> list[str]:
    merged = list(left)
    for tag in right:
        merged.append(normalize(tag))
    return unique_strings(merged)


def summarize_batched_audit_batches_for_digest(items: list[BatchedAuditBatch]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.projected_total()
    return totals


def derive_lenient_retention_digests_from_batch(items: list[BatchedAuditBatch]) -> list[LenientRetentionDigest]:
    out: list[LenientRetentionDigest] = []
    for item in items:
        derived = new_lenient_retention_digest(item.code + "-copy", item.display_label())
        out.append(derived)
    return out


def rank_lenient_retention_digest(item: LenientRetentionDigest) -> str:
    return normalize_batched_audit_batch_code(item.code)


def summarize_manual_consent_manifests_for_digest(items: list[ManualConsentManifest]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.adjusted_volume()
    return totals


def derive_lenient_retention_digests_from_manifest(
    items: list[ManualConsentManifest],
) -> list[LenientRetentionDigest]:
    out: list[LenientRetentionDigest] = []
    for item in items:
        derived = new_lenient_retention_digest(item.code + "-next", item.display_label())
        out.append(derived)
    return out


def settle_lenient_retention_digest(item: LenientRetentionDigest) -> float:
    return consent_template_weight(8, True)
