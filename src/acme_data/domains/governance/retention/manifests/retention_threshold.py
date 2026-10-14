"""Retention thresholds: the record, its validation rules, calculation, policies, and what it derives from other
records.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from acme_data.domains.governance.audit.claim.audit_claim import AuditClaim
from acme_data.domains.governance.audit.claim.audit_override import audit_override_bucket
from acme_data.domains.governance.consent.targets.consent_target import ConsentTarget, consent_target_bucket
from acme_data.kit.flags import Registry
from acme_data.kit.numbers import round_to
from acme_data.kit.text import normalize


class RetentionThresholdStatus(StrEnum):
    """Where a retention threshold is in its life cycle."""

    NEW = "new"
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


@dataclass
class RetentionThreshold:
    """A retention threshold. Its code is unique within a tenant."""

    code: str
    title: str
    owner_id: str
    sequence: int
    attributes: dict[str, str]
    source: str
    country: str
    status: RetentionThresholdStatus

    def is_terminal(self) -> bool:
        """Reports whether the record can no longer change status."""
        match self.status:
            case RetentionThresholdStatus.FAILED:
                return True
        return False

    def can_move_to(self, next_: RetentionThresholdStatus) -> bool:
        match self.status:
            case RetentionThresholdStatus.NEW:
                match next_:
                    case RetentionThresholdStatus.RUNNING:
                        return True
                return False
            case RetentionThresholdStatus.QUEUED:
                return next_ == RetentionThresholdStatus.DONE
            case RetentionThresholdStatus.RUNNING:
                return next_ == RetentionThresholdStatus.FAILED
            case RetentionThresholdStatus.DONE:
                return next_ == RetentionThresholdStatus.FAILED
        return False

    def move_to(self, next_: RetentionThresholdStatus) -> None:
        if not self.can_move_to(next_):
            raise ValueError(f"retention threshold {self.code} cannot move from {self.status} to {next_}")
        self.status = next_

    def label(self) -> str:
        return f"{self.code}: {self.title}"

    def attribute(self, key: str, fallback: str) -> str:
        found = self.attributes.get(key)
        if found is None:
            return fallback
        if found.strip() == "":
            return fallback
        return found

    def measured_value(self) -> float:
        return float(self.sequence)

    def copy(self) -> RetentionThreshold:
        return RetentionThreshold(
            code=self.code,
            title=self.title,
            owner_id=self.owner_id,
            sequence=self.sequence,
            attributes=self.attributes,
            source=self.source,
            country=self.country,
            status=self.status,
        )

    def group_key(self) -> str:
        return normalize(self.source)


def new_retention_threshold(code: str, title: str) -> RetentionThreshold:
    """Starts a retention threshold in status new."""
    return RetentionThreshold(
        code=code,
        title=title,
        owner_id="",
        sequence=0,
        attributes={},
        source="",
        country="",
        status=RetentionThresholdStatus.NEW,
    )


class RetentionThresholdRule(Protocol):
    """A rule a retention threshold must pass. Check returns its problems, or none."""

    def check(self, item: RetentionThreshold) -> list[str]: ...


@dataclass
class RetentionThresholdSourceLengthRule:
    max_length: int

    def check(self, item: RetentionThreshold) -> list[str]:
        size = len(item.source)
        if size > self.max_length:
            return [f"source is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionThresholdRequiredTitleRule:
    message: str

    def check(self, item: RetentionThreshold) -> list[str]:
        if item.title.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionThresholdCodeLengthRule:
    max_length: int

    def check(self, item: RetentionThreshold) -> list[str]:
        size = len(item.code)
        if size > self.max_length:
            return [f"code is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionThresholdOwnerIdLengthRule:
    max_length: int

    def check(self, item: RetentionThreshold) -> list[str]:
        size = len(item.owner_id)
        if size > self.max_length:
            return [f"owner id is {size} characters, more than {self.max_length}"]
        return []


@dataclass
class RetentionThresholdAllowedSourceRule:
    allowed: list[str]

    def check(self, item: RetentionThreshold) -> list[str]:
        if len(self.allowed) == 0:
            return []
        if not normalize(item.source) in self.allowed:
            return [f"source {item.source} is stale"]
        return []


@dataclass
class RetentionThresholdRequiredOwnerIdRule:
    message: str

    def check(self, item: RetentionThreshold) -> list[str]:
        if item.owner_id.strip() == "":
            return [self.message]
        return []


@dataclass
class RetentionThresholdValidator:
    """Runs every rule of a retention threshold."""

    rules: list[RetentionThresholdRule]

    def validate(self, item: RetentionThreshold) -> list[str]:
        problems: list[str] = []
        for rule in self.rules:
            for problem in rule.check(item):
                problems.append(problem)
        return problems

    def require_valid(self, item: RetentionThreshold) -> None:
        problems = self.validate(item)
        if len(problems) > 0:
            raise ValueError(f"{item.label()} is invalid: {'; '.join(problems)}")

    def validate_all(self, items: list[RetentionThreshold]) -> dict[str, list[str]]:
        report: dict[str, list[str]] = {}
        for item in items:
            problems = self.validate(item)
            if len(problems) > 0:
                report[item.code] = problems
        return report


def default_retention_threshold_validator() -> RetentionThresholdValidator:
    return RetentionThresholdValidator(
        rules=[RetentionThresholdSourceLengthRule(max_length=120), RetentionThresholdRequiredTitleRule(message="retention threshold needs an entry"), RetentionThresholdCodeLengthRule(max_length=120), RetentionThresholdOwnerIdLengthRule(max_length=1000), RetentionThresholdAllowedSourceRule(allowed=["adaptive"]), RetentionThresholdRequiredOwnerIdRule(message="retention threshold needs an entry")],
    )


class RetentionThresholdFactor(Protocol):
    """One step of the retention threshold calculation."""

    def describe(self) -> str: ...

    def adjust(self, item: RetentionThreshold, value: float) -> float: ...


@dataclass
class MinimumRetentionThresholdAdjuster:
    minimum: float

    def describe(self) -> str:
        return f"at least {self.minimum}"

    def adjust(self, item: RetentionThreshold, value: float) -> float:
        if value < self.minimum:
            return self.minimum
        return value


@dataclass
class RoundingRetentionThresholdAdjuster:
    step: float

    def describe(self) -> str:
        return f"round to {self.step}"

    def adjust(self, item: RetentionThreshold, value: float) -> float:
        return round_to(value, self.step)


@dataclass
class FlaggedRetentionThresholdAdjuster:
    flags: Registry
    flag: str
    percent: float

    def describe(self) -> str:
        return f"{self.percent} when {self.flag} is on"

    def adjust(self, item: RetentionThreshold, value: float) -> float:
        if not self.flags.enabled(self.flag, item.code):
            return value
        return value * (1.0 + self.percent / 100.0)


@dataclass
class PercentRetentionThresholdAdjuster:
    percent: float

    def describe(self) -> str:
        return f"{self.percent}% change"

    def adjust(self, item: RetentionThreshold, value: float) -> float:
        return value * (1.0 + self.percent / 100.0)


@dataclass
class RetentionThresholdEngine:
    """Runs the retention threshold steps in order and keeps a trace of each."""

    steps: list[RetentionThresholdFactor]
    trace: list[str]
    floor: float
    ceiling: float

    def price(self, item: RetentionThreshold) -> float:
        current = item.measured_value()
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

    def evaluate_all(self, items: list[RetentionThreshold]) -> dict[str, float]:
        results: dict[str, float] = {}
        for item in items:
            results[item.code] = self.price(item)
        return results


def default_retention_threshold_engine(flags: Registry) -> RetentionThresholdEngine:
    return RetentionThresholdEngine(
        steps=[MinimumRetentionThresholdAdjuster(minimum=17.3), RoundingRetentionThresholdAdjuster(step=0.25), FlaggedRetentionThresholdAdjuster(flags=flags, flag="retention-threshold-adaptive", percent=9.9), PercentRetentionThresholdAdjuster(percent=6.7)],
        trace=[],
        floor=2.9,
        ceiling=35103.5,
    )


def normalize_retention_threshold_code(code: str) -> str:
    """Puts a retention threshold code in its canonical RT- form."""
    clean = code.strip().upper()
    if clean == "":
        return ""
    if clean.startswith("RT-"):
        return clean
    return f"RT-{clean.replace(' ', '-')}"


def retention_threshold_bucket(value: float) -> str:
    lower = round_to(value - 25.0, 50.0)
    return f"{lower}-{lower + 50.0}"


def summarize_audit_claims_for_threshold(items: list[AuditClaim]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_volume()
    return totals


def derive_retention_thresholds_from_claim(items: list[AuditClaim]) -> list[RetentionThreshold]:
    out: list[RetentionThreshold] = []
    for item in items:
        derived = new_retention_threshold(item.code + "-copy", item.label())
        out.append(derived)
    return out


def plan_retention_threshold(item: RetentionThreshold) -> str:
    return audit_override_bucket(item.measured_value())


def summarize_consent_targets_for_threshold(items: list[ConsentTarget]) -> dict[str, float]:
    totals: dict[str, float] = {}
    for item in items:
        if item.is_terminal():
            continue
        totals[item.group_key()] = totals.get(item.group_key(), 0.0) + item.weighted_value()
    return totals


def derive_retention_thresholds_from_target(items: list[ConsentTarget]) -> list[RetentionThreshold]:
    out: list[RetentionThreshold] = []
    for item in items:
        derived = new_retention_threshold(item.code + "-plan", item.label())
        out.append(derived)
    return out


def project_retention_threshold(item: RetentionThreshold) -> str:
    return consent_target_bucket(item.measured_value())
